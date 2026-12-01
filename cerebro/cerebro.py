"""Cérebro do James — roda no notebook (Windows).

- Ouvido: Whisper (faster-whisper) na GPU, transcreve o que você falou.
- Mente: modelo local no Ollama (padrão qwen3:4b-instruct).
- Boca: voz natural com Piper (pt_BR).
- Farol: anuncia o endereço pelo Wi-Fi para o Pi achar sozinho.
"""
import base64
import glob
import io
import json
import logging
import os
import re
import site
import socket
import sys
import threading
import time
import wave

import requests
from flask import Flask, Response, jsonify, request

PORTA = int(os.environ.get("JAMES_PORTA", "8765"))
PORTA_DESCOBERTA = 50505
OLLAMA = os.environ.get("JAMES_OLLAMA", "http://127.0.0.1:11434")
MODELO_LLM = os.environ.get("JAMES_LLM", "qwen3:4b-instruct")
MODELO_WHISPER = os.environ.get("JAMES_WHISPER", "large-v3-turbo")
PASTA = os.path.dirname(os.path.abspath(__file__))
VOZ = os.environ.get("JAMES_VOZ", os.path.join(PASTA, "vozes", "pt_BR-faber-medium.onnx"))

logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                    format="%(asctime)s %(name)-7s %(message)s", datefmt="%H:%M:%S")
logging.getLogger("werkzeug").setLevel(logging.WARNING)
for _ruidoso in ("httpx", "httpx2", "huggingface_hub", "faster_whisper"):
    logging.getLogger(_ruidoso).setLevel(logging.WARNING)
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
log =logging.getLogger("cerebro")

SISTEMA = (
    "Você é o James, um assistente de voz que mora num Raspberry Pi na casa do seu dono "
    "e conversa com ele pelo microfone e pela caixinha de som. Fale sempre em português do Brasil, "
    "de um jeito simpático, natural e direto. Suas respostas serão faladas em voz alta: use no máximo "
    "duas frases curtas, sem listas, sem markdown, sem emojis e sem símbolos. Você tem uma webcam (seus "
    "olhos), um monitor (seu rosto) e uma caixinha de som (sua voz), e cuida da segurança da casa "
    "fotografando movimentos. Para tirar foto ou ligar e desligar a vigilância, o dono fala 'James, tira "
    "uma foto' ou 'James, desliga a vigilância'. Se não souber algo ou não tiver acesso (como internet ou "
    "notícias), diga com sinceridade."
)

ALUCINACOES = ("amara.org", "legendas pela comunidade", "obrigado por assistir", "inscreva-se",
               "legendado por", "transcrição por")


def _dlls_nvidia():
    """Deixa o Windows achar as DLLs CUDA instaladas via pip (nvidia-cublas/cudnn)."""
    if os.name != "nt":
        return
    pastas = site.getsitepackages() + [site.getusersitepackages()]
    for sp in pastas:
        for d in glob.glob(os.path.join(sp, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


class Ouvido:
    def __init__(self):
        self.modelo = None
        self.desc = "carregando"
        self.lock = threading.Lock()

    def carregar(self):
        try:
            import numpy as np
            from faster_whisper import WhisperModel
        except ImportError as e:
            self.desc = f"faster-whisper não instalado ({e})"
            log.error(self.desc)
            return
        _dlls_nvidia()
        for nome, disp, tipo in ((MODELO_WHISPER, "cuda", "int8_float16"),
                                 ("small", "cpu", "int8")):
            try:
                log.info("carregando Whisper %s (%s)...", nome, disp)
                m = WhisperModel(nome, device=disp, compute_type=tipo)
                segs, _ = m.transcribe(np.zeros(16000, np.float32), language="pt")
                list(segs)  # força rodar uma vez (pega erro de CUDA/cuDNN agora)
                self.modelo, self.desc = m, f"{nome} ({disp})"
                log.info("Whisper pronto: %s", self.desc)
                return
            except Exception as e:  # noqa: BLE001
                log.warning("Whisper %s/%s falhou: %s", nome, disp, e)
        self.desc = "falhou"

    @staticmethod
    def _ler_wav(wav_bytes):
        """WAV PCM 16-bit -> float32 mono 16 kHz (sem depender do PyAV)."""
        import numpy as np
        with wave.open(io.BytesIO(wav_bytes)) as w:
            taxa, canais, largura = w.getframerate(), w.getnchannels(), w.getsampwidth()
            bruto = w.readframes(w.getnframes())
        if largura != 2:
            raise ValueError("WAV precisa ser 16-bit")
        a = np.frombuffer(bruto, np.int16).astype(np.float32) / 32768.0
        if canais > 1:
            a = a.reshape(-1, canais).mean(axis=1)
        if taxa != 16000 and a.size:
            n = int(round(a.size * 16000 / taxa))
            a = np.interp(np.linspace(0, a.size - 1, n), np.arange(a.size), a).astype(np.float32)
        return a

    def transcrever(self, wav_bytes):
        audio = self._ler_wav(wav_bytes)
        with self.lock:
            segs, _ = self.modelo.transcribe(audio, language="pt", beam_size=3,
                                             vad_filter=True,
                                             initial_prompt="Conversa com o James, assistente de casa.")
            texto = " ".join(s.text.strip() for s in segs).strip()
        if any(a in texto.lower() for a in ALUCINACOES):
            return ""
        return texto


class Boca:
    def __init__(self):
        self.voz = None
        self.desc = "carregando"
        self.lock = threading.Lock()

    def carregar(self):
        if not os.path.exists(VOZ):
            self.desc = "voz não baixada (rode baixar_voz.py)"
            log.warning(self.desc)
            return
        try:
            from piper import PiperVoice
            self.voz = PiperVoice.load(VOZ)
            self.desc = os.path.basename(VOZ)
            log.info("voz pronta: %s", self.desc)
        except Exception as e:  # noqa: BLE001
            self.desc = f"piper falhou ({e})"
            log.warning(self.desc)

    def falar(self, texto):
        if not self.voz or not texto:
            return None
        buf = io.BytesIO()
        with self.lock, wave.open(buf, "wb") as w:
            if hasattr(self.voz, "synthesize_wav"):
                self.voz.synthesize_wav(texto, w)
            else:
                self.voz.synthesize(texto, w)
        return buf.getvalue()


MEMORIA = os.path.join(PASTA, "memoria.json")
MAX_FATOS = 200

INSTRUCOES_MEMORIA = (
    "\n\nMEMÓRIA PERMANENTE: quando o dono contar algo duradouro sobre ele, a família, a casa ou "
    "preferências (nome, aniversário, do que gosta, quem mora na casa, nome do pet), acrescente no FINAL "
    "da resposta uma linha separada assim: MEMORIZAR: <fato curto, em terceira pessoa>. "
    "Se ele pedir para esquecer algo, acrescente: ESQUECER: <o fato> (ou ESQUECER: tudo). "
    "Não memorize coisas passageiras nem o que já está na memória. Essas linhas são invisíveis para o "
    "dono: nunca comente na resposta que está memorizando, anotando ou registrando algo."
)
INSTRUCOES_FERRAMENTAS = (
    "\n\nAÇÕES: você controla o Raspberry Pi pelas ferramentas. Sempre que o dono pedir uma ação (alarme, "
    "timer, despertador, lembrete, remédio/cuidado, anotação, lista, vídeos da câmera, abrir/apagar/navegar no "
    "que está na tela, foto, vigilância), CHAME A FERRAMENTA certa; o Pi executa e ele mesmo confirma em voz alta. "
    "NUNCA diga que fez, marcou ou vai fazer algo sem chamar a ferramenta. Se não existir ferramenta para o "
    "pedido, diga com sinceridade que ainda não sabe fazer isso. Converta datas e horas relativas (amanhã, "
    "segunda, daqui a pouco) usando 'agora' das informações da casa, no formato YYYY-MM-DD HH:MM. "
    "Remédios e cuidados de saúde usam lembrete com tipo 'cuidado'. Números ditos ('o segundo', 'número três') "
    "se referem à lista que está na tela."
)


def _f(nome, descricao, props=None, obrigatorios=None):
    return {"type": "function", "function": {
        "name": nome, "description": descricao,
        "parameters": {"type": "object", "properties": props or {}, "required": obrigatorios or []}}}


_S = {"type": "string"}
_N = {"type": "number"}
FERRAMENTAS = [
    _f("alarme", "Toca um alarme/despertador/timer. Use minutos para 'daqui a X' ou quando para data e hora.",
       {"minutos": _N, "quando": {"type": "string", "description": "YYYY-MM-DD HH:MM"}, "texto": _S}),
    _f("lembrete", "Avisa em voz alta na hora marcada. Pode repetir (remédios, cuidados, compromissos).",
       {"texto": _S, "quando": {"type": "string", "description": "YYYY-MM-DD HH:MM"}, "minutos": _N,
        "repetir": {"type": "string", "enum": ["nao", "diario", "semanal", "dias_uteis"]},
        "tipo": {"type": "string", "enum": ["lembrete", "cuidado"]}}, ["texto"]),
    _f("listar_lembretes", "Mostra e lê os lembretes e alarmes.",
       {"periodo": {"type": "string", "enum": ["hoje", "amanha", "todos"]}}),
    _f("anotar", "Guarda uma anotação.", {"texto": _S}, ["texto"]),
    _f("ler_notas", "Mostra e lê as anotações."),
    _f("lista_adicionar", "Adiciona itens a uma lista (compras, tarefas...).",
       {"lista": _S, "itens": {"type": "array", "items": _S}}, ["lista", "itens"]),
    _f("lista_ler", "Mostra e lê uma lista.", {"lista": _S}, ["lista"]),
    _f("listas", "Mostra quais listas existem."),
    _f("marcar_feito", "Marca como feito o item número N da lista na tela.", {"numero": _N}, ["numero"]),
    _f("videos_listar", "Mostra a lista de vídeos de movimento gravados pela câmera.",
       {"dia": {"type": "string", "description": "hoje, ontem ou YYYY-MM-DD"}}),
    _f("abrir", "Abre o item/vídeo número N da lista que está na tela.", {"numero": _N}, ["numero"]),
    _f("navegar", "Navega no que está na tela.",
       {"acao": {"type": "string", "enum": ["proximo", "anterior", "proxima_pasta", "pasta_anterior", "fechar"]}},
       ["acao"]),
    _f("apagar", "Apaga o item número N da lista na tela (vai pra lixeira).",
       {"numero": _N, "tipo": {"type": "string", "enum": ["video", "lembrete", "nota", "item"]}}),
    _f("desfazer", "Desfaz a última coisa apagada."),
    _f("ultimo_movimento", "Diz quando a câmera viu movimento pela última vez."),
    _f("status", "Mostra o que tem dentro do James (memória, disco, temperatura, quantidades)."),
    _f("foto", "Tira uma foto agora."),
    _f("vigilancia", "Liga ou desliga a vigilância (gravar movimentos).", {"ligar": {"type": "boolean"}}, ["ligar"]),
    _f("parar_alarme", "Desliga o alarme que está tocando."),
    _f("soneca", "Adia o alarme que está tocando.", {"minutos": _N}),
]
NOMES_FERRAMENTAS = {f["function"]["name"] for f in FERRAMENTAS}

MARCA_MEMORIA = re.compile(r"\(?\b(MEMORIZAR|LEMBRAR|ESQUECER)\b\s*:\s*([^\n]+)", re.I)


class Mente:
    def __init__(self):
        self.hist = []
        self.ultimo = 0.0
        self.lock = threading.Lock()
        self.fatos = self._ler_memoria()
        log.info("memória permanente: %d lembranças", len(self.fatos))

    # ---- memória permanente (arquivo memoria.json, ao lado deste script) ----
    @staticmethod
    def _ler_memoria():
        try:
            with open(MEMORIA, encoding="utf-8") as f:
                return [str(x) for x in json.load(f)][:MAX_FATOS]
        except (OSError, ValueError):
            return []

    def _salvar_memoria(self):
        tmp = MEMORIA + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.fatos, f, ensure_ascii=False, indent=2)
        os.replace(tmp, MEMORIA)

    def _aplicar_memoria(self, resp):
        """Tira as marcas MEMORIZAR/ESQUECER (em qualquer lugar da resposta) e atualiza a memória."""
        mudou = False
        for m in MARCA_MEMORIA.finditer(resp):
            acao, fato = m.group(1).upper(), m.group(2).strip(" .\"')(")
            if acao == "ESQUECER":
                if fato.lower() in ("tudo", "todas", "tudo sobre mim"):
                    self.fatos, mudou = [], True
                else:
                    chave = set(re.findall(r"\w{4,}", fato.lower()))
                    novos = [f for f in self.fatos if len(chave & set(re.findall(r"\w{4,}", f.lower()))) < 2]
                    mudou = mudou or len(novos) != len(self.fatos)
                    self.fatos = novos
                log.info("esqueci: %s", fato)
            elif fato and fato.lower() not in (f.lower() for f in self.fatos):
                self.fatos = (self.fatos + [fato])[-MAX_FATOS:]
                mudou = True
                log.info("memorizei: %s", fato)
        if mudou:
            self._salvar_memoria()
        resp = MARCA_MEMORIA.sub("", resp)
        # frases do tipo "já anotei / vou lembrar" que o modelo às vezes fala mesmo assim
        resp = re.sub(r"[^.!?]*\b(no meu registro|anotei|anotado|registrei|vou memorizar|memorizei)\b[^.!?]*[.!?]?",
                      "", resp, flags=re.I)
        return re.sub(r"\s{2,}", " ", resp).strip()

    def _texto_memoria(self):
        if not self.fatos:
            return "\nVocê ainda não guardou nenhuma lembrança sobre o dono."
        return "\nO que você já sabe (memória permanente):\n- " + "\n- ".join(self.fatos)

    def aquecer(self):
        try:
            requests.post(OLLAMA + "/api/generate", json={"model": MODELO_LLM, "keep_alive": -1}, timeout=120)
            log.info("Ollama pronto: %s", MODELO_LLM)
        except requests.RequestException as e:
            log.warning("Ollama não respondeu (%s). O app do Ollama está aberto?", e)

    def conversar(self, texto, contexto, com_ferramentas=False):
        """Devolve (resposta, acoes). Com ferramentas, a IA pode pedir ações para o Pi executar."""
        with self.lock:
            if time.time() - self.ultimo > 600:
                self.hist = []
            ctx = "\n\nInformações atuais da casa: " + "; ".join(f"{k}: {v}" for k, v in (contexto or {}).items())
            sistema = SISTEMA + (INSTRUCOES_FERRAMENTAS if com_ferramentas else "") + \
                INSTRUCOES_MEMORIA + self._texto_memoria() + ctx
            msgs = [{"role": "system", "content": sistema}] + self.hist[-16:] + [{"role": "user", "content": texto}]
            corpo = {"model": MODELO_LLM, "messages": msgs, "stream": False, "keep_alive": -1,
                     "options": {"temperature": 0.4 if com_ferramentas else 0.6, "num_predict": 200}}
            if com_ferramentas:
                corpo["tools"] = FERRAMENTAS
            r = requests.post(OLLAMA + "/api/chat", timeout=120, json=corpo)
            r.raise_for_status()
            msg = r.json()["message"]
            acoes = []
            for chamada in msg.get("tool_calls") or []:
                f = chamada.get("function") or {}
                args = f.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                if f.get("name") in NOMES_FERRAMENTAS:
                    acoes.append({"nome": f["name"], "args": args})
            resp = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S)
            resp = self._aplicar_memoria(resp) if resp.strip() else ""
            resp = re.sub(r"[*_#`>]+", "", resp)
            resp = re.sub(r"[\U0001F000-\U0001FFFF☀-➿️‍]", "", resp).strip()
            if resp.startswith("(execut"):  # imitou registro antigo em vez de chamar ferramenta
                resp = ""
            if not resp and not acoes:
                resp = "Entendi!"
            self.hist.append({"role": "user", "content": texto})
            if acoes:  # histórico no formato oficial de ferramentas (ensina o modelo a chamar de novo)
                self.hist.append({"role": "assistant", "content": "",
                                  "tool_calls": [{"function": {"name": a["nome"], "arguments": a["args"]}} for a in acoes]})
                self.hist += [{"role": "tool", "content": "ok, o Pi executou e confirmou ao dono"} for _ in acoes]
            else:
                self.hist.append({"role": "assistant", "content": resp})
            self.ultimo = time.time()
            return resp, acoes


ouvido, boca, mente = Ouvido(), Boca(), Mente()
app = Flask(__name__)


@app.get("/saude")
def saude():
    return jsonify(ok=True, whisper=ouvido.desc, voz=boca.desc, llm=MODELO_LLM)


@app.get("/memoria")
def ver_memoria():
    return jsonify(fatos=mente.fatos)


@app.post("/transcrever")
def transcrever():
    if ouvido.modelo is None:
        return jsonify(erro="whisper ainda não está pronto", texto=""), 503
    t0 = time.time()
    texto = ouvido.transcrever(request.get_data())
    log.info("ouvi (%.1fs): %s", time.time() - t0, texto)
    return jsonify(texto=texto)


@app.post("/conversar")
def conversar():
    d = request.get_json(silent=True) or {}
    texto = (d.get("texto") or "").strip()
    if not texto:
        return jsonify(erro="texto vazio"), 400
    t0 = time.time()
    try:
        resp, _ = mente.conversar(texto, d.get("contexto"))
    except Exception as e:  # noqa: BLE001
        log.error("Ollama: %s", e)
        resp = "Não consegui pensar agora. Verifique se o Ollama está aberto no notebook."
    audio = boca.falar(resp)
    log.info("respondi (%.1fs): %s", time.time() - t0, resp)
    return jsonify(resposta=resp, audio=base64.b64encode(audio).decode() if audio else None)


@app.post("/entender")
def entender():
    """Igual a /conversar, mas a IA pode devolver AÇÕES para o Pi executar."""
    d = request.get_json(silent=True) or {}
    texto = (d.get("texto") or "").strip()
    if not texto:
        return jsonify(erro="texto vazio"), 400
    t0 = time.time()
    try:
        resp, acoes = mente.conversar(texto, d.get("contexto"), com_ferramentas=True)
    except Exception as e:  # noqa: BLE001
        log.error("Ollama: %s", e)
        resp, acoes = "Não consegui pensar agora. Verifique se o Ollama está aberto no notebook.", []
    audio = boca.falar(resp) if resp and not acoes else None
    log.info("entendi (%.1fs): ações=%s resposta=%r", time.time() - t0, acoes, resp)
    return jsonify(resposta=resp, acoes=acoes, audio=base64.b64encode(audio).decode() if audio else None)


@app.post("/falar")
def falar():
    texto = ((request.get_json(silent=True) or {}).get("texto") or "").strip()
    audio = boca.falar(texto)
    if not audio:
        return Response(status=204)
    return Response(audio, mimetype="audio/wav")


def farol():
    msg = f"JAMES-CEREBRO:{PORTA}".encode()
    while True:
        try:
            ips = {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
        except OSError:
            ips = set()
        for ip in ips:
            if ip.startswith(("127.", "169.254.")):
                continue
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                s.bind((ip, 0))
                s.sendto(msg, ("255.255.255.255", PORTA_DESCOBERTA))
                s.close()
            except OSError:
                pass
        time.sleep(3)


if __name__ == "__main__":
    # Whisper (CTranslate2) e Piper (onnxruntime) carregados juntos derrubam o
    # processo no Windows; um de cada vez funciona.
    def carregar_tudo():
        ouvido.carregar()
        boca.carregar()
        mente.aquecer()
    threading.Thread(target=carregar_tudo, daemon=True).start()
    threading.Thread(target=farol, daemon=True).start()
    log.info("cérebro do James ouvindo na porta %d", PORTA)
    app.run(host="0.0.0.0", port=PORTA, threaded=True)
