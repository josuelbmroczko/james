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
CREATE TABLE IF NOT EXISTS lancamentos (      -- finanças: cada gasto ou entrada
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    data TEXT NOT NULL,                       -- 'YYYY-MM-DD HH:MM:SS'
    tipo TEXT NOT NULL DEFAULT 'saida',       -- saida | entrada
    valor REAL NOT NULL,
    categoria TEXT NOT NULL DEFAULT 'Outros',
    descricao TEXT NOT NULL DEFAULT '',
    forma TEXT NOT NULL DEFAULT '',           -- pix, cartão, dinheiro...
    apagado INTEGER NOT NULL DEFAULT 0,
    criado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contas (           -- contas a pagar
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    descricao TEXT NOT NULL,
    valor REAL NOT NULL DEFAULT 0,
    vencimento TEXT NOT NULL,                 -- 'YYYY-MM-DD'
    repetir TEXT NOT NULL DEFAULT 'nao',      -- nao | mensal
    paga INTEGER NOT NULL DEFAULT 0,
    categoria TEXT NOT NULL DEFAULT 'Contas da casa',
    apagado INTEGER NOT NULL DEFAULT 0,
    criado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orcamento (        -- limite mensal por categoria
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    categoria TEXT NOT NULL,
    limite REAL NOT NULL,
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


TABELAS = ("lembretes", "notas", "itens", "lancamentos", "contas", "orcamento")


class Dados:
    def __init__(self, arquivo=ARQUIVO):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(arquivo, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(ESQUEMA)
        self._migrar()
        self.db.commit()
        self.ultimo_apagado = None  # (tabela, [ids]) para desfazer
        self.mudou = threading.Event()  # avisa a sincronização com a planilha

    def _migrar(self):
        """Colunas pra sincronizar com o Google Sheets: uid (igual nos dois lados), atualizado e sinc.
        Triggers marcam 'atualizado' sozinhos em qualquer mudança feita no Pi."""
        for t in TABELAS:
            cols = {r[1] for r in self.db.execute(f"PRAGMA table_info({t})")}
            if "uid" not in cols:
                self.db.execute(f"ALTER TABLE {t} ADD COLUMN uid TEXT")
            if "atualizado" not in cols:
                self.db.execute(f"ALTER TABLE {t} ADD COLUMN atualizado TEXT")
            if "sinc" not in cols:
                self.db.execute(f"ALTER TABLE {t} ADD COLUMN sinc INTEGER NOT NULL DEFAULT 0")
            self.db.execute(f"UPDATE {t} SET uid = lower(hex(randomblob(16))) WHERE uid IS NULL")
            self.db.execute(f"UPDATE {t} SET atualizado = criado WHERE atualizado IS NULL")
            # o trigger de inserção só mexe se faltar uid/atualizado, e o de mudança ignora essa
            # correção (senão um disparava o outro e a hora "mudava" sozinha, num vai e vem sem fim)
            self.db.executescript(f"""
                DROP TRIGGER IF EXISTS {t}_novo;
                DROP TRIGGER IF EXISTS {t}_mudou;
                CREATE TRIGGER {t}_novo AFTER INSERT ON {t}
                WHEN NEW.uid IS NULL OR NEW.atualizado IS NULL BEGIN
                  UPDATE {t} SET uid = COALESCE(NEW.uid, lower(hex(randomblob(16)))),
                                 atualizado = COALESCE(NEW.atualizado, datetime('now','localtime'))
                  WHERE id = NEW.id;
                END;
                CREATE TRIGGER {t}_mudou AFTER UPDATE ON {t}
                WHEN NEW.atualizado IS OLD.atualizado AND NEW.sinc IS OLD.sinc AND NEW.uid IS OLD.uid BEGIN
                  UPDATE {t} SET atualizado = datetime('now','localtime') WHERE id = NEW.id;
                END;""")

    def _exec(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
        if sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            self.mudou.set()
        return cur

    # ---------------------------------------------------------------- sincronização (Google Sheets)
    def todas(self, tabela):
        assert tabela in TABELAS
        with self.lock:
            return [dict(r) for r in self.db.execute(f"SELECT * FROM {tabela}").fetchall()]

    def importar(self, tabela, uid, campos, atualizado):
        """Grava o que veio da planilha (sem disparar nova sincronização)."""
        assert tabela in TABELAS
        with self.lock:
            existe = self.db.execute(f"SELECT id FROM {tabela} WHERE uid=?", (uid,)).fetchone()
            if existe:
                sets = ", ".join(f"{k}=?" for k in campos)
                self.db.execute(f"UPDATE {tabela} SET {sets}, apagado=0, sinc=1, atualizado=? WHERE uid=?",
                                (*campos.values(), atualizado, uid))
            else:
                campos = dict(campos)
                campos.setdefault("criado", atualizado)
                nomes = ", ".join(list(campos) + ["uid", "atualizado", "sinc"])
                marcas = ", ".join("?" * (len(campos) + 3))
                self.db.execute(f"INSERT INTO {tabela} ({nomes}) VALUES ({marcas})", (*campos.values(), uid, atualizado, 1))
            self.db.commit()

    def marcar_sinc(self, tabela, uid):
        with self.lock:
            self.db.execute(f"UPDATE {tabela} SET sinc=1 WHERE uid=? AND sinc=0", (uid,))
            self.db.commit()

    def purgar(self, tabela, uid):
        with self.lock:
            self.db.execute(f"DELETE FROM {tabela} WHERE uid=?", (uid,))
            self.db.commit()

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
        assert tabela in TABELAS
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
