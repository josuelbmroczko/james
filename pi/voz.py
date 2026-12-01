"""Voz do James, pensada para o Raspberry Pi 3.

O Pi NÃO fica reconhecendo fala o tempo todo (isso trava um Pi 3). Ele só
detecta quando alguém está falando (energia do som, custo quase zero), recorta
a frase e:
  - notebook ligado: manda a frase pro Whisper na GPU (rápido e preciso);
  - notebook desligado: reconhece offline com Vosk, só aquela frase.
Se a frase tiver "James", executa o pedido. Depois de responder, fica 6 s em
modo conversa (pode falar de novo sem repetir "James").
"""
import collections
import io
import json
import logging
import math
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
import wave

import numpy as np

from estado import nomear_thread

log = logging.getLogger("voz")

TAXA = 16000          # tudo é processado a 16 kHz
BLOCO_S = 0.1         # tamanho do bloco de áudio
JANELA_CONVERSA = 6.0 # segundos para continuar falando sem dizer "James"
JANELA_MODO_CONVERSA = 30.0  # no modo conversa: encerra após 30 s de silêncio
PREFIXOS_NOME = ("jeim", "djeim", "jame", "jaim", "dzeim")
INICIO_CONVERSA = (" vamos conversar", " modo conversa", " bater um papo", " bater papo",
                   " conversa comigo", " quero conversar", " conversar um pouco")
FIM_CONVERSA = (" tchau", " pode parar", " encerrar conversa", " encerra a conversa", " fim da conversa",
                " chega de conversa", " ate mais", " ate logo", " sair do modo conversa")
SAUDACOES = {"", "o", "oi", "ei", "ola", "e", "ai", "hey", "fala", "opa", "bom", "dia", "boa", "tarde", "noite"}
ENCHIMENTO = {"", "hum", "hm", "hmm", "ah", "eh", "e", "uhum", "ahn", "o", "a"}


def normalizar(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]", " ", t)


def achar_alto_falante(cfg):
    """Prefere caixinha USB; senão a saída P2 (fone) do Pi; senão o padrão."""
    if cfg["alto_falante"]:
        return cfg["alto_falante"]
    try:
        saida = subprocess.run(["aplay", "-l"], capture_output=True, text=True, timeout=5).stdout
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return "default"
    cartoes = re.findall(r"^card \d+: (\S+) \[(.*?)\]", saida, re.M)
    for chave in ("usb", "headphones"):
        for cid, nome in cartoes:
            if chave in (cid + " " + nome).lower():
                return f"plughw:CARD={cid},DEV=0"
    return "default"


class Voz(threading.Thread):
    def __init__(self, cfg, estado, cerebro):
        super().__init__(daemon=True, name="voz")
        self.cfg = cfg
        self.estado = estado
        self.cerebro = cerebro
        self.comandos = None  # definido em james.py
        self.cozinha = None   # definido em james.py
        self.fila = queue.Queue(maxsize=600)
        self.mudo = threading.Event()
        self.lock_fala = threading.Lock()
        self.alto_falante = achar_alto_falante(cfg)
        self.estado.set(alto_falante=self.alto_falante)
        self.alvos = {normalizar(p).strip() for p in cfg["palavras_ativacao"]}
        self.taxa_mic = TAXA
        self.ruido = 200.0
        self.conversa_ate = 0.0
        self.modo_conversa = False
        self.modelo = None
        self._rec = None
        self._bip = self._criar_bip()

    # ------------------------------------------------------------ microfone
    def _achar_microfone(self):
        import sounddevice as sd
        nome = self.cfg["microfone"].lower()
        cands = [(i, d) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
        if nome:
            for i, d in cands:
                if nome in d["name"].lower():
                    return i, d
        for i, d in cands:
            if any(k in d["name"].lower() for k in ("usb", "cam", "webcam")):
                return i, d
        if cands:
            return cands[0]
        raise RuntimeError("nenhum microfone encontrado (a webcam está ligada?)")

    def _callback(self, indata, frames, t, status):
        if self.mudo.is_set():
            return
        dados = indata[:, 0] if indata.ndim > 1 else indata
        try:
            self.fila.put_nowait(np.ascontiguousarray(dados).copy())
        except queue.Full:
            pass

    def _abrir_stream(self):
        """Tenta abrir direto a 16 kHz (sem custo de conversão); se o microfone
        não aceitar, usa a taxa dele e converte."""
        import sounddevice as sd
        idx, dev = self._achar_microfone()
        self.estado.set(microfone=dev["name"])
        taxas = [TAXA, int(dev["default_samplerate"]), 48000, 44100]
        for taxa in dict.fromkeys(taxas):
            for canais in (1, 2):
                if canais > dev["max_input_channels"]:
                    continue
                try:
                    s = sd.InputStream(device=idx, samplerate=taxa, channels=canais, dtype="int16",
                                       blocksize=int(taxa * BLOCO_S), callback=self._callback)
                    s.start()
                    self.taxa_mic = taxa
                    log.info("microfone: %s (%d Hz) | alto-falante: %s", dev["name"], taxa, self.alto_falante)
                    return s
                except Exception:  # noqa: BLE001
                    continue
        raise RuntimeError("não consegui abrir o microfone")

    def _para_16k(self, a):
        if self.taxa_mic == TAXA:
            return a
        if self.taxa_mic == 48000:  # divisão exata: média de 3 amostras
            n = len(a) // 3 * 3
            return a[:n].reshape(-1, 3).mean(axis=1).astype(np.int16)
        f = a.astype(np.float32)
        f = np.convolve(f, np.ones(3, np.float32) / 3, mode="same")  # filtro passa-baixa simples
        n = int(len(f) * TAXA / self.taxa_mic)
        return np.interp(np.linspace(0, len(f) - 1, n), np.arange(len(f)), f).astype(np.int16)

    def _esvaziar_fila(self):
        while True:
            try:
                self.fila.get_nowait()
            except queue.Empty:
                return

    @staticmethod
    def _rms(a):
        if not a.size:
            return 0.0
        f = a.astype(np.float32)
        return math.sqrt(float(np.mean(f * f)))

    @staticmethod
    def _wav(audio):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(TAXA)
            w.writeframes(audio.tobytes())
        return buf.getvalue()

    # ------------------------------------------------------------ detecção de fala
    def _frases(self):
        """Gera cada frase falada (np.int16 a 16 kHz)."""
        pre = collections.deque(maxlen=4)  # 0,4 s antes do início da fala
        falando, buf, silencio, voz_s, dur = False, [], 0.0, 0.0, 0.0
        while True:
            try:
                bruto = self.fila.get(timeout=1)
            except queue.Empty:
                self._fim_conversa()
                continue
            a = self._para_16k(bruto)
            rms = self._rms(a)
            if not falando:
                self.ruido = self.ruido * 0.95 + min(rms, 4000.0) * 0.05
                if rms > max(self.ruido * 2.2, 250.0):
                    falando, buf, silencio, voz_s, dur = True, list(pre) + [a], 0.0, BLOCO_S, BLOCO_S
                else:
                    pre.append(a)
                    self._fim_conversa()
                continue
            buf.append(a)
            dur += BLOCO_S
            if rms > max(self.ruido * 1.6, 180.0):
                silencio = 0.0
                voz_s += BLOCO_S
            else:
                silencio += BLOCO_S
            if silencio >= 0.7 or dur >= 12.0:
                falando = False
                pre.clear()
                if voz_s >= 0.25:
                    yield np.concatenate(buf)

    def _fim_conversa(self):
        if time.time() <= self.conversa_ate:
            return
        if self.modo_conversa:
            self.modo_conversa = False
            self.estado.set(conversando=False)
            log.info("modo conversa encerrado (silêncio)")
        if self.estado.modo == "ouvindo":
            self.estado.set(modo="ocioso")

    def _janela(self):
        return time.time() + (JANELA_MODO_CONVERSA if self.modo_conversa else JANELA_CONVERSA)

    # ------------------------------------------------------------ reconhecimento
    def _carregar_vosk(self):
        if self.modelo is not None:
            return True
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel
            SetLogLevel(-1)
            self.modelo = Model(self.cfg["modelo_vosk"])
            self._rec = KaldiRecognizer(self.modelo, TAXA)
            return True
        except Exception as e:  # noqa: BLE001
            log.error("reconhecedor offline indisponível: %s", e)
            return False

    def _reconhecer(self, audio):
        if self.cerebro.online:
            try:
                return self.cerebro.transcrever(self._wav(audio)), "notebook"
            except Exception as e:  # noqa: BLE001
                log.warning("notebook não transcreveu (%s), usando offline", e)
        if not self._carregar_vosk():
            return "", "offline"
        self._rec.Reset()
        self._rec.AcceptWaveform(audio.tobytes())
        return json.loads(self._rec.FinalResult()).get("text", ""), "offline"

    def _separar_pedido(self, texto):
        """Devolve (chamou_james, pedido_sem_o_nome)."""
        palavras = texto.split()
        for i, p in enumerate(palavras):
            n = normalizar(p).strip()
            if n in self.alvos or n.startswith(PREFIXOS_NOME):
                antes, depois = palavras[:i], palavras[i + 1:]
                if all(normalizar(w).strip() in SAUDACOES for w in antes):
                    antes = []  # "Oi James, ..." / "Ô James, ..."
                resto = " ".join(antes + depois)
                return True, resto.strip(" ,.!?;:-")
        return False, texto.strip()

    # ------------------------------------------------------------ fala
    @staticmethod
    def _criar_bip():
        caminho = os.path.join(tempfile.gettempdir(), "james_bip.wav")
        taxa = 22050
        t = np.arange(int(taxa * 0.12)) / taxa
        onda = np.sin(2 * np.pi * 988 * t) * np.minimum(1, (0.12 - t) * 40) * 0.35
        with wave.open(caminho, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(taxa)
            w.writeframes((onda * 32767).astype(np.int16).tobytes())
        return caminho

    def bip(self):
        try:
            subprocess.Popen(["aplay", "-q", "-D", self.alto_falante, self._bip])
        except FileNotFoundError:
            pass

    def falar(self, texto, audio=None):
        if not texto:
            return
        with self.lock_fala:
            self.estado.set(modo="falando", resposta=texto)
            if audio is None and self.cerebro.online:
                try:
                    audio = self.cerebro.falar(texto)
                except Exception as e:  # noqa: BLE001
                    log.warning("voz do notebook falhou: %s", e)
            self.mudo.set()
            fd, caminho = tempfile.mkstemp(suffix=".wav")
            try:
                with os.fdopen(fd, "wb") as f:
                    if audio:
                        f.write(audio)
                if not audio:
                    subprocess.run(["espeak-ng", "-v", self.cfg["voz_offline"], "-s", "160",
                                    "-w", caminho, texto], check=False, timeout=30)
                subprocess.run(["aplay", "-q", "-D", self.alto_falante, caminho], check=False, timeout=120)
            except Exception as e:  # noqa: BLE001
                log.error("erro ao falar: %s", e)
            finally:
                try:
                    os.unlink(caminho)
                except OSError:
                    pass
                time.sleep(0.25)
                self._esvaziar_fila()
                self.mudo.clear()
                self.estado.set(modo="ocioso")

    # ------------------------------------------------------------ laço principal
    def run(self):
        nomear_thread("james-voz")
        primeira = True
        while True:
            try:
                stream = self._abrir_stream()
            except Exception as e:  # noqa: BLE001
                log.error("%s; tentando de novo em 10s", e)
                self.estado.set(modo="ocioso")
                time.sleep(10)
                continue
            if primeira:
                primeira = False
                self.estado.set(modo="ocioso")
                self.falar(f"Olá, eu sou o {self.cfg['nome']}. Estou pronto.")
            try:
                with stream:
                    for frase in self._frases():
                        self._tratar(frase)
            except Exception as e:  # noqa: BLE001
                log.error("microfone parou (%s); reabrindo", e)
                time.sleep(2)

    def _tratar(self, frase):
        # com alarme tocando, qualquer frase vale (pra "para" desligar sem dizer James)
        em_conversa = self.modo_conversa or time.time() < self.conversa_ate or bool(self.estado.alarme)
        t0 = time.time()
        texto, onde = self._reconhecer(frase)
        texto = (texto or "").strip()
        if not texto:
            return
        if self.cozinha:
            from cozinha import eh_latido
            if eh_latido(texto):
                log.info("escutei latido: %r", texto)
                from conversas import registrar
                registrar(origem="voz", para_james=False, ouviu=texto, rota="latido")
                self.cozinha.latido()
                return
        chamou, pedido = self._separar_pedido(texto)
        log.info("escutei (%s, %.1fs): %r%s", onde, time.time() - t0, texto,
                 "  -> PARA O JAMES" if (chamou or em_conversa) else "")
        if not chamou and not em_conversa:
            from conversas import registrar
            registrar(origem=f"voz ({onde})", para_james=False, ouviu=texto)
            return
        n = " " + " ".join(normalizar(pedido).split()) + " "
        if not chamou and n.strip() in ENCHIMENTO:
            return  # "hum", "ah"... não vale resposta
        if not pedido:  # disse só "James": espera o pedido
            self.bip()
            self.conversa_ate = self._janela()
            self.estado.set(modo="ouvindo", ouvido="", resposta="")
            return

        if any(p in n for p in INICIO_CONVERSA):
            self.modo_conversa = True
            self.estado.set(conversando=True, ouvido=pedido)
            log.info("modo conversa LIGADO")
            self.falar("Claro, vamos conversar! Pode falar à vontade, sem dizer meu nome. "
                       "Quando quiser parar, é só dizer tchau.")
            self.conversa_ate = self._janela()
            self.estado.set(modo="ouvindo")
            return
        if self.modo_conversa and any(p in n for p in FIM_CONVERSA):
            self.modo_conversa = False
            self.conversa_ate = 0.0
            self.estado.set(conversando=False, ouvido=pedido)
            log.info("modo conversa DESLIGADO")
            self.falar("Tchau! Foi bom conversar. Se precisar, é só me chamar.")
            return

        so_alarme = bool(self.estado.alarme) and not chamou and not (
            self.modo_conversa or time.time() < self.conversa_ate)
        if not so_alarme:
            self.estado.set(modo="pensando", ouvido=pedido)
        t1 = time.time()
        resposta, audio = self.comandos.responder(pedido, so_local=so_alarme, origem=f"voz ({onde})")
        if resposta is None:
            return
        log.info("respondo (%.1fs): %r", time.time() - t1, resposta)
        self.falar(resposta, audio)
        self.conversa_ate = self._janela()
        self.estado.set(modo="ouvindo")

    # ------------------------------------------------------------ teste
    def testar(self):
        """Mostra o que o James entende de cada frase. Fale (Ctrl+C sai)."""
        stream = self._abrir_stream()
        print(f"Microfone: {self.estado.microfone} ({self.taxa_mic} Hz). Fale...")
        with stream:
            for frase in self._frases():
                t0 = time.time()
                texto, onde = self._reconhecer(frase)
                chamou, pedido = self._separar_pedido(texto or "")
                print(f"  [{onde} {time.time() - t0:.1f}s] {texto!r}  chamou={chamou} pedido={pedido!r}")
