"""Dados do James, guardados no próprio Pi (SQLite): lembretes/alarmes,
anotações e listas. Apagar nunca é definitivo na hora: vai pra lixeira e dá
pra desfazer."""
import datetime
import os
import sqlite3
import threading

from config import BASE

ARQUIVO = os.path.join(BASE, "dados.db")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS lembretes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    texto TEXT NOT NULL,
    quando TEXT NOT NULL,              -- 'YYYY-MM-DD HH:MM:SS' (hora local)
    repetir TEXT NOT NULL DEFAULT 'nao', -- nao | diario | semanal | dias_uteis
    tipo TEXT NOT NULL DEFAULT 'lembrete', -- lembrete | alarme | cuidado
    ativo INTEGER NOT NULL DEFAULT 1,
    apagado INTEGER NOT NULL DEFAULT 0,
    criado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    texto TEXT NOT NULL,
    apagado INTEGER NOT NULL DEFAULT 0,
    criado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS itens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lista TEXT NOT NULL,
    texto TEXT NOT NULL,
    feito INTEGER NOT NULL DEFAULT 0,
    apagado INTEGER NOT NULL DEFAULT 0,
    criado TEXT NOT NULL
);
"""

FMT = "%Y-%m-%d %H:%M:%S"


def agora():
    return datetime.datetime.now().replace(microsecond=0)


def nome_lista(t):
    t = (t or "geral").strip().lower()
    for prefixo in ("lista de ", "lista do ", "lista da ", "lista "):
        if t.startswith(prefixo):
            t = t[len(prefixo):]
    return t or "geral"


class Dados:
    def __init__(self, arquivo=ARQUIVO):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(arquivo, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(ESQUEMA)
        self.db.commit()
        self.ultimo_apagado = None  # (tabela, [ids]) para desfazer

    def _exec(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _todos(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    # ---------------------------------------------------------------- lembretes
    def criar_lembrete(self, texto, quando, repetir="nao", tipo="lembrete"):
        q = quando.strftime(FMT) if isinstance(quando, datetime.datetime) else quando
        cur = self._exec("INSERT INTO lembretes (texto, quando, repetir, tipo, criado) VALUES (?,?,?,?,?)",
                         (texto, q, repetir, tipo, agora().strftime(FMT)))
        return cur.lastrowid

    def lembretes(self, ate=None, tipo=None):
        sql = "SELECT * FROM lembretes WHERE ativo=1 AND apagado=0"
        args = []
        if ate:
            sql += " AND quando <= ?"
            args.append(ate.strftime(FMT))
        if tipo:
            sql += " AND tipo = ?"
            args.append(tipo)
        return self._todos(sql + " ORDER BY quando", args)

    def vencidos(self):
        return self._todos("SELECT * FROM lembretes WHERE ativo=1 AND apagado=0 AND quando <= ? ORDER BY quando",
                           (agora().strftime(FMT),))

    def concluir(self, lem):
        """Depois de tocar: desativa, ou agenda a próxima vez se repetir."""
        prox = proxima_vez(lem)
        if prox:
            self._exec("UPDATE lembretes SET quando=? WHERE id=?", (prox.strftime(FMT), lem["id"]))
        else:
            self._exec("UPDATE lembretes SET ativo=0 WHERE id=?", (lem["id"],))

    def adiar(self, lem_id, minutos):
        q = (agora() + datetime.timedelta(minutes=minutos)).strftime(FMT)
        self._exec("UPDATE lembretes SET quando=?, ativo=1 WHERE id=?", (q, lem_id))

    # ---------------------------------------------------------------- notas
    def anotar(self, texto):
        return self._exec("INSERT INTO notas (texto, criado) VALUES (?,?)", (texto, agora().strftime(FMT))).lastrowid

    def notas(self):
        return self._todos("SELECT * FROM notas WHERE apagado=0 ORDER BY id")

    # ---------------------------------------------------------------- listas
    def adicionar_itens(self, lista, itens):
        lista = nome_lista(lista)
        for t in itens:
            t = t.strip(" .,")
            if t:
                self._exec("INSERT INTO itens (lista, texto, criado) VALUES (?,?,?)", (lista, t, agora().strftime(FMT)))
        return lista

    def itens(self, lista):
        return self._todos("SELECT * FROM itens WHERE lista=? AND apagado=0 ORDER BY feito, id", (nome_lista(lista),))

    def listas(self):
        return self._todos("SELECT lista, COUNT(*) AS total, SUM(feito) AS feitos FROM itens "
                           "WHERE apagado=0 GROUP BY lista ORDER BY lista")

    def marcar_feito(self, item_id, feito=True):
        self._exec("UPDATE itens SET feito=? WHERE id=?", (1 if feito else 0, item_id))

    # ---------------------------------------------------------------- apagar / desfazer
    def apagar(self, tabela, ids):
        assert tabela in ("lembretes", "notas", "itens")
        ids = list(ids)
        for i in ids:
            self._exec(f"UPDATE {tabela} SET apagado=1 WHERE id=?", (i,))
        self.ultimo_apagado = (tabela, ids)

    def desfazer(self):
        if not self.ultimo_apagado:
            return 0
        tabela, ids = self.ultimo_apagado
        for i in ids:
            self._exec(f"UPDATE {tabela} SET apagado=0 WHERE id=?", (i,))
        self.ultimo_apagado = None
        return len(ids)

    def resumo(self):
        return {
            "lembretes": len(self.lembretes(tipo="lembrete")) + len(self.lembretes(tipo="cuidado")),
            "alarmes": len(self.lembretes(tipo="alarme")),
            "notas": len(self.notas()),
            "listas": len(self.listas()),
        }


def proxima_vez(lem):
    rep = lem.get("repetir", "nao")
    if rep == "nao":
        return None
    q = datetime.datetime.strptime(lem["quando"], FMT)
    passo = {"diario": 1, "semanal": 7, "dias_uteis": 1}.get(rep)
    if not passo:
        return None
    agora_ = agora()
    while q <= agora_ or (rep == "dias_uteis" and q.weekday() >= 5):
        q += datetime.timedelta(days=passo)
    return q
