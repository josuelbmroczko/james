"""Decide o que fazer com cada pedido:
1) entendedor local (instantâneo, funciona offline);
2) senão, a IA do notebook entende e devolve AÇÕES; o Pi executa e confirma
   com base no que realmente fez (a IA nunca "finge" que fez algo);
3) se não for ação, é conversa: fala a resposta da IA."""
import base64
import datetime
import logging

from acoes import DIAS, Acoes
from config import salvar_chave
import re
import time

from conversas import registrar

from entender_local import interpretar, norm

log = logging.getLogger("comandos")


class Comandos:
    def __init__(self, cfg, estado, camera, cerebro, dados, agenda):
        self.cfg = cfg
        self.estado = estado
        self.camera = camera
        self.cerebro = cerebro
        self.acoes = Acoes(cfg, estado, dados, camera, agenda, lambda v: salvar_chave("vigilancia_ligada", v))

    def set_vigilancia(self, ligada):
        self.acoes.a_vigilancia(bool(ligada))

    def contexto(self):
        e = self.estado
        a = datetime.datetime.now()
        ult = (datetime.datetime.fromtimestamp(e.ultimo_movimento).strftime("%d/%m %H:%M")
               if e.ultimo_movimento else "nenhum desde que liguei")
        ctx = {
            "agora": f"{DIAS[a.weekday()]}, {a:%Y-%m-%d %H:%M}",
            "vigilância": "ligada" if e.vigilancia else "desligada",
            "último movimento": ult,
            "alarme tocando agora": e.alarme or "não",
            "última coisa que você (James) falou": e.resposta or "-",
        }
        tela = e.tela or {}
        if tela.get("tipo") == "lista":
            itens = "; ".join(f"{tela['inicio'] + i + 1}) {t}" for i, t in enumerate(tela["linhas"]))
            ctx["na tela agora"] = f"{tela['titulo']}: {itens}"
        elif tela.get("tipo") == "video":
            ctx["na tela agora"] = tela["titulo"]
        return ctx

    def _executar(self, lista):
        falas = [self.acoes.executar(nome, args) for nome, args in lista]
        return " ".join(f for f in falas if f)

    def responder(self, texto, so_local=False, origem="voz"):
        """Devolve (resposta, audio_wav_ou_None). Com so_local, devolve (None, None) se não for comando local.
        Toda conversa vai pro diário (conversas.jsonl) pra dar pra revisar e melhorar depois."""
        t0 = time.time()
        self._rota, self._acoes = "?", []
        resposta, audio = self._responder(texto, so_local)
        if resposta is not None:
            registrar(origem=origem, para_james=True, pedido=texto, rota=self._rota,
                      acoes=[[n, a] for n, a in self._acoes], resposta=resposta, segundos=round(time.time() - t0, 1))
        return resposta, audio

    def _responder(self, texto, so_local=False):
        pendente = bool(self.acoes.pendente)
        local = interpretar(texto, self.estado.tela, bool(self.estado.alarme), pendente)
        if local:
            log.info("entendi localmente: %s", local)
            self._rota, self._acoes = "local", local
            return self._executar(local), None
        if so_local:
            return None, None

        # habilidades que ele mesmo criou (pelo gatilho)
        hab = self.acoes.habilidades.achar(texto) if self.acoes.habilidades else None
        if hab:
            log.info("habilidade pelo gatilho: %s", hab)
            self._rota, self._acoes = f"habilidade:{hab}", []
            return self.acoes.a_usar_habilidade(hab, texto), None

        if self.cerebro.online:
            try:
                habs = self.acoes.habilidades.descricoes() if self.acoes.habilidades else []
                r = self.cerebro.entender(texto, self.contexto(), habs)
            except Exception as e:  # noqa: BLE001
                log.warning("cérebro falhou: %s", e)
                return "Tive um problema pra falar com o notebook.", None
            acoes = [(a.get("nome"), a.get("args") or {}) for a in (r.get("acoes") or []) if a.get("nome")]
            for nome, args in acoes:  # o modelo às vezes esquece a repetição: confere na frase original
                if nome == "lembrete" and args.get("repetir", "nao") == "nao":
                    n = norm(texto)
                    if re.search(r"\b(todo dia|todos os dias|diariamente|toda manha|toda noite)\b", n):
                        args["repetir"] = "diario"
                    elif re.search(r"\b(dias uteis|segunda a sexta)\b", n):
                        args["repetir"] = "dias_uteis"
                    elif re.search(r"\b(toda semana|semanalmente|toda (segunda|terca|quarta|quinta|sexta)|todo (sabado|domingo))\b", n):
                        args["repetir"] = "semanal"
            self._rota, self._acoes = "ia", acoes
            if acoes:
                log.info("IA pediu ações: %s", acoes)
                fala = self._executar(acoes)
                if fala:
                    return fala, None
            audio = base64.b64decode(r["audio"]) if r.get("audio") else None
            return (r.get("resposta") or "Hum, fiquei sem resposta."), audio

        self._rota = "offline"
        return ("Meu cérebro tá desligado lá no notebook, então agora eu sou só um Raspberry burro: entendo "
                "alarme, lembrete, anotação, lista, vídeo, foto, vigilância e as habilidades que eu criei."), None
