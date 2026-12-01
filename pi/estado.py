import ctypes
import threading
import time


def nomear_thread(nome):
    """Dá nome à thread no Linux (aparece no htop e no medir.py)."""
    try:
        ctypes.CDLL("libc.so.6").prctl(15, nome.encode()[:15], 0, 0, 0)
    except (OSError, AttributeError):
        pass


class Estado:
    """Estado compartilhado entre voz, câmera, tela e painel web."""

    def __init__(self, cfg):
        self.lock = threading.Lock()
        self.modo = "iniciando"  # iniciando | ocioso | ouvindo | pensando | falando
        self.ouvido = ""
        self.resposta = ""
        self.vigilancia = bool(cfg["vigilancia_ligada"])
        self.camera_ok = False
        self.movimento_agora = False
        self.gravando_evento = False
        self.ultimo_movimento = None  # timestamp
        self.eventos_hoje = 0
        self.cerebro_online = False
        self.conversando = False
        self.alarme = ""          # texto do alarme tocando agora
        self.aviso = ""           # último lembrete avisado (mostrado na tela)
        self.aviso_ate = 0.0
        self.tela = None          # o que o monitor mostra além do rosto (lista, vídeo, status)
        self.tela_ate = 0.0
        self.microfone = ""
        self.alto_falante = ""
        self.inicio = time.time()

    def set(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def como_dict(self):
        with self.lock:
            return {
                "modo": self.modo,
                "ouvido": self.ouvido,
                "resposta": self.resposta,
                "vigilancia": self.vigilancia,
                "camera_ok": self.camera_ok,
                "camera_fps": getattr(self, "camera_fps", None),
                "movimento_agora": self.movimento_agora,
                "gravando_evento": self.gravando_evento,
                "ultimo_movimento": self.ultimo_movimento,
                "eventos_hoje": self.eventos_hoje,
                "cerebro_online": self.cerebro_online,
                "conversando": self.conversando,
                "alarme": self.alarme,
                "aviso": self.aviso if time.time() < self.aviso_ate else "",
                "microfone": self.microfone,
                "alto_falante": self.alto_falante,
                "ligado_ha": int(time.time() - self.inicio),
            }
