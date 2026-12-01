"""Sincroniza listas, lembretes e anotações com o Google Sheets.

Os dois lados podem mudar: você edita a planilha, ou fala com o James. Cada
registro tem um ID igual nos dois lados e a hora da última mudança; a versão
mais nova ganha. Apagar de um lado apaga do outro. Sem internet, o James
continua funcionando com a cópia local e sincroniza quando a conexão voltar.

A planilha é acessada por um Apps Script publicado como "App da Web" (grátis,
sem servidor), protegido por um token."""
import datetime
import logging
import threading
import time

import requests

from config import salvar_chave
from estado import nomear_thread

log = logging.getLogger("planilha")

# coluna da planilha -> coluna do banco do Pi
CAMPOS = {
    "itens": {"lista": "lista", "texto": "texto", "feito": "feito", "criado": "criado"},
    "lembretes": {"texto": "texto", "quando": "quando", "repetir": "repetir", "tipo": "tipo", "ativo": "ativo"},
    "notas": {"texto": "texto", "criado": "criado"},
    "lancamentos": {"data": "data", "tipo": "tipo", "valor": "valor", "categoria": "categoria",
                    "descricao": "descricao", "forma": "forma"},
    "contas": {"descricao": "descricao", "valor": "valor", "vencimento": "vencimento", "repetir": "repetir",
               "paga": "paga", "categoria": "categoria"},
    "orcamento": {"categoria": "categoria", "limite": "limite"},
}


def _numero(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    t = str(v or "").replace("R$", "").strip()
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None
INTERVALO = 60


def _bool(v, padrao=False):
    if isinstance(v, bool):
        return v
    if v in ("", None):
        return padrao
    return str(v).strip().lower() in ("true", "verdadeiro", "1", "sim", "x")


def _data(v):
    """Aceita 'YYYY-MM-DD HH:MM:SS' (do script) e 'DD/MM/YYYY HH:MM' (digitado como texto)."""
    v = str(v or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(v, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


class Planilha(threading.Thread):
    def __init__(self, cfg, estado, dados):
        super().__init__(daemon=True, name="planilha")
        self.cfg = cfg
        self.estado = estado
        self.dados = dados
        self.agora = threading.Event()
        self.status = {"configurada": False, "ultima": None, "erro": None, "mudancas": 0}

    @property
    def url(self):
        return self.cfg.get("planilha_url") or ""

    @property
    def token(self):
        return self.cfg.get("planilha_token") or ""

    def configurar(self, url=None, token=None):
        if url is not None:
            self.cfg["planilha_url"] = url.strip()
            salvar_chave("planilha_url", self.cfg["planilha_url"])
        if token is not None:
            self.cfg["planilha_token"] = token.strip()
            salvar_chave("planilha_token", self.cfg["planilha_token"])
        self.agora.set()

    def resumo(self):
        return dict(self.status, configurada=bool(self.url and self.token), tem_token=bool(self.token))

    # ------------------------------------------------------------ conversão
    def _do_remoto(self, tabela, r):
        """Linha da planilha -> campos do banco (ou None se a linha for inválida)."""
        if tabela == "lancamentos":
            from financas import categorizar
            valor = _numero(r.get("valor"))
            if valor is None:
                return None
            tipo = "entrada" if str(r.get("tipo") or "").strip().lower() in ("entrada", "receita", "recebi") else "saida"
            desc = str(r.get("descricao") or "").strip()
            return {"data": _data(r.get("data")) or _agora(), "tipo": tipo, "valor": abs(valor),
                    "categoria": str(r.get("categoria") or "").strip() or categorizar(desc, tipo),
                    "descricao": desc, "forma": str(r.get("forma") or "").strip()}
        if tabela == "contas":
            desc = str(r.get("descricao") or "").strip()
            venc = _data(r.get("vencimento"))
            if not desc or not venc:
                return None
            return {"descricao": desc, "valor": _numero(r.get("valor")) or 0.0, "vencimento": venc[:10],
                    "repetir": "mensal" if str(r.get("repetir") or "").strip().lower() == "mensal" else "nao",
                    "paga": 1 if _bool(r.get("paga")) else 0,
                    "categoria": str(r.get("categoria") or "").strip() or "Contas da casa"}
        if tabela == "orcamento":
            cat, lim = str(r.get("categoria") or "").strip(), _numero(r.get("limite"))
            return {"categoria": cat, "limite": lim} if cat and lim is not None else None
        texto = str(r.get("texto") or "").strip()
        if not texto:
            return None
        if tabela == "itens":
            return {"lista": (str(r.get("lista") or "compras").strip().lower() or "compras"), "texto": texto,
                    "feito": 1 if _bool(r.get("feito")) else 0, "criado": _data(r.get("criado")) or _agora()}
        if tabela == "lembretes":
            quando = _data(r.get("quando"))
            if not quando:
                return None
            rep = str(r.get("repetir") or "nao").strip()
            tipo = str(r.get("tipo") or "lembrete").strip()
            return {"texto": texto, "quando": quando,
                    "repetir": rep if rep in ("nao", "diario", "semanal", "dias_uteis") else "nao",
                    "tipo": tipo if tipo in ("lembrete", "cuidado", "alarme") else "lembrete",
                    "ativo": 1 if _bool(r.get("ativo"), padrao=True) else 0}
        return {"texto": texto, "criado": _data(r.get("criado")) or _agora()}

    def _pro_remoto(self, tabela, l):
        o = {"id": l["uid"], "atualizado": l["atualizado"]}
        for col_planilha, col_banco in CAMPOS[tabela].items():
            v = l.get(col_banco)
            if col_banco in ("feito", "ativo", "paga"):
                v = bool(v)
            o[col_planilha] = v
        return o

    # ------------------------------------------------------------ sincronizar
    def _chamar(self, corpo=None):
        if corpo is None:
            r = requests.get(self.url, params={"token": self.token}, timeout=30)
        else:
            r = requests.post(self.url, json=dict(corpo, token=self.token), timeout=60)
        r.raise_for_status()
        d = r.json()
        if d.get("erro"):
            raise RuntimeError(d["erro"])
        return d["dados"]

    def sincronizar(self):
        remoto = self._chamar()
        salvar, apagar, mudancas = {}, {}, 0
        for tabela in CAMPOS:
            linhas = {str(r.get("id")): r for r in remoto.get(tabela, []) if r.get("id")}
            locais = {l["uid"]: l for l in self.dados.todas(tabela)}
            for uid, r in linhas.items():
                l = locais.get(uid)
                ra = _data(r.get("atualizado")) or ""
                if l is None:
                    campos = self._do_remoto(tabela, r)
                    if campos:
                        self.dados.importar(tabela, uid, campos, ra or _agora())
                        mudancas += 1
                elif l["apagado"]:
                    apagar.setdefault(tabela, []).append(uid)
                elif ra > (l["atualizado"] or ""):
                    campos = self._do_remoto(tabela, r)
                    if campos:
                        self.dados.importar(tabela, uid, campos, ra)
                        mudancas += 1
                elif (l["atualizado"] or "") > ra:
                    salvar.setdefault(tabela, []).append(self._pro_remoto(tabela, l))
                elif not l["sinc"]:
                    self.dados.marcar_sinc(tabela, uid)
            for uid, l in locais.items():
                if uid in linhas:
                    continue
                if l["apagado"] or l["sinc"]:  # apagado aqui e lá, ou apagado na planilha
                    self.dados.purgar(tabela, uid)
                    mudancas += 0 if l["apagado"] else 1
                elif not (tabela == "lembretes" and not l["ativo"]):  # novo no Pi: manda pra planilha
                    salvar.setdefault(tabela, []).append(self._pro_remoto(tabela, l))
        if salvar or apagar:
            self._chamar({"salvar": salvar, "apagar": apagar})
            for tabela, itens in salvar.items():
                for o in itens:
                    self.dados.marcar_sinc(tabela, o["id"])
            for tabela, uids in apagar.items():
                for uid in uids:
                    self.dados.purgar(tabela, uid)
        enviados = sum(map(len, salvar.values())) + sum(map(len, apagar.values()))
        if mudancas or enviados:
            log.info("planilha: %d mudanças recebidas, %d enviadas", mudancas, enviados)
        return mudancas, enviados

    def run(self):
        nomear_thread("james-planilha")
        while True:
            if self.url and self.token:
                try:
                    recebidas, enviadas = self.sincronizar()
                    self.status.update(ultima=time.time(), erro=None,
                                       mudancas=self.status["mudancas"] + recebidas + enviadas)
                except Exception as e:  # noqa: BLE001
                    if self.status.get("erro") != str(e):
                        log.warning("planilha: %s", e)
                    self.status["erro"] = str(e)[:200]
            # espera o intervalo, ou acorda antes se algo mudou no Pi
            fim = time.time() + INTERVALO
            while time.time() < fim:
                if self.agora.wait(1) or self.dados.mudou.is_set():
                    self.agora.clear()
                    self.dados.mudou.clear()
                    time.sleep(2)  # junta várias mudanças seguidas num envio só
                    break


def _agora():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
