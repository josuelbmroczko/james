"""Vigia da cozinha (uma câmera de frente pra geladeira, fogão e pia).

Zonas são retângulos na imagem (marcados no Gerenciador do PC), em frações 0-1:
  geladeira  -> comparada com uma foto de referência dela FECHADA
  fogao      -> procura cor de chama (azul / laranja) acima do normal dela DESLIGADA
  saida      -> (opcional) porta/passagem: movimento aqui com fogão ligado = "vai sair?"
Avisos:
  - geladeira aberta há mais de X min
  - fogão ligado há mais de Y min
  - fogão ligado e ninguém se mexendo na cozinha há Z min
  - alguém passando pela saída com o fogão ligado
O fogão também pode ser marcado por voz ("liguei o fogão" / "desliguei o fogão"),
que é o único jeito com fogão elétrico/indução (não tem chama pra ver)."""
import json
import logging
import os
import random
import subprocess
import threading
import time

import cv2
import numpy as np

from config import BASE
from estado import nomear_thread

log = logging.getLogger("cozinha")

ARQ = os.path.join(BASE, "cozinha.json")
PASTA_SONS = os.path.join(BASE, "sons")
TAM = (64, 48)

PADRAO = {
    "ativo": True,
    "zonas": {},                 # nome -> [x, y, w, h] em frações da imagem
    "geladeira_min": 1.0,        # avisa se a geladeira ficar aberta mais que isso
    "geladeira_limiar": 18,      # diferença média (0-255) pra considerar aberta
    "fogao_max_min": 30,         # avisa se o fogão ficar ligado mais que isso
    "fogao_limiar": 0.012,       # fração de pixels "chama" acima do normal
    "sem_ninguem_min": 3,        # fogão ligado e ninguém se mexendo
    "repetir_min": 2,            # repete os avisos a cada X min enquanto continuar
    "latido_ativo": True,
    "latido_intervalo_s": 30,
}

FALAS = {
    "geladeira": ["Ô, a geladeira tá aberta faz {t}. Fecha essa porra, a conta de luz agradece.",
                  "Geladeira aberta há {t}. Tá esperando a comida sair andando?",
                  "Ei, a geladeira continua aberta. Já faz {t}."],
    "fogao_tempo": ["O fogão tá ligado faz {t}. Tá tudo sob controle aí ou eu chamo os bombeiros?",
                    "Atenção: fogão ligado há {t}. Só confirmando que você não esqueceu."],
    "sem_ninguem": ["Ei! O fogão tá ligado e não tem ninguém na cozinha faz {t}!",
                    "Fogão ligado e cozinha vazia há {t}. Volta aqui antes de queimar tudo!"],
    "saida": ["Opa, vai sair? O fogão tá ligado!", "Ei, peraí! Esqueceu o fogão ligado!"],
    "latido": ["Fica quieto! Xiiiiiu!", "Silêncio aí! Xiiiu!", "Ei, chega de latir! Xiiiiu!"],
}


def eh_latido(texto):
    """O Whisper escreve latido como 'Au! Au!', 'auau', '(cachorro latindo)', '[latidos]'...
    Só conta se a frase for SÓ isso (não dispara com 'meu cachorro comeu')."""
    import re
    import unicodedata
    t = unicodedata.normalize("NFD", (texto or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    if re.search(r"[\(\[\*][^\)\]\*]*(lat|cachorro|cao|dog|bark)[^\)\]\*]*[\)\]\*]", t):
        return True
    limpo = re.sub(r"[^a-z ]", " ", t).split()
    return bool(limpo) and all(re.fullmatch(r"(a+u+|u+a+u+|au(au)+|latid\w*|latindo|woof|ruff|rau+)", p) for p in limpo)


def falar_tempo(seg):
    m = int(seg // 60)
    if m < 1:
        return f"{int(seg)} segundo{'s' if int(seg) != 1 else ''}"
    if m < 60:
        return f"{m} minuto{'s' if m > 1 else ''}"
    h, m = divmod(m, 60)
    return f"{h} hora{'s' if h > 1 else ''}" + (f" e {m} minutos" if m else "")


class Cozinha(threading.Thread):
    def __init__(self, cfg, estado, camera, voz):
        super().__init__(daemon=True, name="cozinha")
        self.estado = estado
        self.camera = camera
        self.voz = voz
        self.conf = dict(PADRAO)
        try:
            with open(ARQ, encoding="utf-8") as f:
                self.conf.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.refs = {}
        for z in ("geladeira", "fogao"):
            p = os.path.join(BASE, f"cozinha_ref_{z}.npy")
            if os.path.exists(p):
                self.refs[z] = np.load(p)
        self.fogao_manual = None      # True/False quando o dono fala; None = só a câmera
        self.geladeira_desde = None
        self.fogao_desde = None
        self.ultimo_mov = time.time()
        self.avisado = {}
        self.ultimo_latido = 0.0
        self._anterior = None
        self.medidas = {}
        os.makedirs(PASTA_SONS, exist_ok=True)

    # ------------------------------------------------------------ configuração
    def salvar(self):
        with open(ARQ, "w", encoding="utf-8") as f:
            json.dump(self.conf, f, indent=2)

    def definir_zonas(self, zonas):
        limpas = {}
        for nome, r in (zonas or {}).items():
            if nome in ("geladeira", "fogao", "saida") and r and len(r) == 4:
                x, y, w, h = [min(1.0, max(0.0, float(v))) for v in r]
                if w > 0.02 and h > 0.02:
                    limpas[nome] = [x, y, w, h]
        self.conf["zonas"] = limpas
        self.salvar()

    def calibrar(self, zona):
        """Guarda como referência o estado ATUAL da zona (geladeira fechada / fogão desligado)."""
        q = self.camera.quadro
        if q is None or zona not in self.conf["zonas"]:
            return False
        ref = self._recorte(q, zona)
        if ref is None:
            return False
        self.refs[zona] = ref
        np.save(os.path.join(BASE, f"cozinha_ref_{zona}.npy"), ref)
        log.info("referência da %s calibrada", zona)
        return True

    # ------------------------------------------------------------ visão
    def _recorte(self, q, zona):
        r = self.conf["zonas"].get(zona)
        if not r:
            return None
        H, W = q.shape[:2]
        x, y = int(r[0] * W), int(r[1] * H)
        w, h = max(4, int(r[2] * W)), max(4, int(r[3] * H))
        corte = q[y:y + h, x:x + w]
        return cv2.resize(corte, TAM, interpolation=cv2.INTER_AREA) if corte.size else None

    @staticmethod
    def _cinza(img):
        return cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.int16)

    @staticmethod
    def _chama(img):
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        azul = (h >= 95) & (h <= 130) & (s > 110) & (v > 110)
        laranja = (h <= 22) & (s > 90) & (v > 200)
        return float(np.mean(azul | laranja))

    def _geladeira_aberta(self, q):
        atual = self._recorte(q, "geladeira")
        ref = self.refs.get("geladeira")
        if atual is None or ref is None:
            return None
        dif = float(np.mean(np.abs(self._cinza(atual) - self._cinza(ref))))
        self.medidas["geladeira_dif"] = round(dif, 1)
        return dif > self.conf["geladeira_limiar"]

    def _fogao_ligado(self, q):
        if self.fogao_manual is not None:
            return self.fogao_manual
        atual = self._recorte(q, "fogao")
        if atual is None:
            return None
        base = self._chama(self.refs["fogao"]) if "fogao" in self.refs else 0.0
        chama = self._chama(atual)
        self.medidas["fogao_chama"] = round(chama, 4)
        return chama - base > self.conf["fogao_limiar"]

    def _movimento(self, q):
        """Movimento de gente (ignora a zona do fogão, onde chama e fumaça mexem sozinhas)."""
        peq = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(q, (80, 60)), cv2.COLOR_BGR2GRAY), (5, 5), 0)
        mov, saida = False, False
        if self._anterior is not None:
            mask = cv2.absdiff(peq, self._anterior) > 25
            f = self.conf["zonas"].get("fogao")
            if f:
                mask[int(f[1] * 60):int((f[1] + f[3]) * 60), int(f[0] * 80):int((f[0] + f[2]) * 80)] = False
            mov = mask.mean() > 0.015
            s = self.conf["zonas"].get("saida")
            if s:
                area = mask[int(s[1] * 60):int((s[1] + s[3]) * 60), int(s[0] * 80):int((s[0] + s[2]) * 80)]
                saida = area.size > 0 and area.mean() > 0.08
        self._anterior = peq
        return mov, saida

    # ------------------------------------------------------------ avisos
    def _avisar(self, tipo, desde=None, intervalo_min=None):
        agora = time.time()
        intervalo = 60 * (intervalo_min if intervalo_min is not None else self.conf["repetir_min"])
        if agora - self.avisado.get(tipo, 0) < intervalo:
            return
        self.avisado[tipo] = agora
        texto = random.choice(FALAS[tipo]).format(t=falar_tempo(agora - desde) if desde else "")
        log.info("AVISO cozinha: %s", texto)
        self.estado.set(aviso=texto, aviso_ate=agora + 120)
        threading.Thread(target=self.voz.falar, args=(texto,), daemon=True).start()

    def marcar_fogao(self, ligado):
        self.fogao_manual = bool(ligado) if ligado is not None else None
        if ligado:
            self.fogao_desde = self.fogao_desde or time.time()
        else:
            self.fogao_desde = None
            self.avisado.pop("fogao_tempo", None)

    def resumo(self):
        agora = time.time()
        return {
            "ativo": self.conf["ativo"],
            "zonas": self.conf["zonas"],
            "calibrado": sorted(self.refs),
            "geladeira": ("aberta há " + falar_tempo(agora - self.geladeira_desde)) if self.geladeira_desde else
                         ("fechada" if "geladeira" in self.refs else "não calibrada"),
            "fogao": ("ligado há " + falar_tempo(agora - self.fogao_desde)) if self.fogao_desde else
                     ("desligado" if self.conf["zonas"].get("fogao") or self.fogao_manual is not None else "sem zona"),
            "fogao_por_voz": self.fogao_manual is not None,
            "sem_movimento_s": int(agora - self.ultimo_mov),
            "medidas": self.medidas,
            "som_latido": self.som_latido(),
            "config": {k: self.conf[k] for k in ("geladeira_min", "fogao_max_min", "sem_ninguem_min", "repetir_min",
                                                   "geladeira_limiar", "fogao_limiar", "latido_ativo")},
        }

    # ------------------------------------------------------------ latido
    def som_latido(self):
        for ext in ("wav", "mp3"):
            p = os.path.join(PASTA_SONS, f"latido.{ext}")
            if os.path.exists(p):
                return os.path.basename(p)
        return None

    def latido(self, forcar=False):
        if not forcar and (not self.conf["latido_ativo"] or
                           time.time() - self.ultimo_latido < self.conf["latido_intervalo_s"]):
            return False
        self.ultimo_latido = time.time()
        som = self.som_latido()
        log.info("latido! respondendo com %s", som or "a própria voz")
        if som:
            p = os.path.join(PASTA_SONS, som)
            cmd = ["aplay", "-q", "-D", self.voz.alto_falante, p] if som.endswith(".wav") else \
                  ["mpg123", "-q", "-a", self.voz.alto_falante.replace("plughw:", "hw:"), p]
            self.voz.mudo.set()
            try:
                subprocess.run(cmd, timeout=30, check=False)
            except (OSError, subprocess.SubprocessError) as e:
                log.warning("não consegui tocar o som do latido: %s", e)
            finally:
                time.sleep(0.3)
                self.voz.mudo.clear()
        else:
            self.voz.falar(random.choice(FALAS["latido"]))
        return True

    # ------------------------------------------------------------ laço
    def run(self):
        nomear_thread("james-cozinha")
        while True:
            time.sleep(1.0)
            try:
                if self.conf["ativo"] and self.conf["zonas"]:
                    self._passo()
            except Exception as e:  # noqa: BLE001
                log.warning("cozinha: %s", e)

    def _passo(self):
        q = self.camera.quadro
        if q is None:
            return
        agora = time.time()
        c = self.conf
        mov, saida = self._movimento(q)
        if mov:
            self.ultimo_mov = agora

        aberta = self._geladeira_aberta(q)
        if aberta:
            self.geladeira_desde = self.geladeira_desde or agora
            if agora - self.geladeira_desde > c["geladeira_min"] * 60:
                self._avisar("geladeira", self.geladeira_desde, intervalo_min=1)
        elif aberta is False:
            if self.geladeira_desde:
                log.info("geladeira fechada (ficou aberta %s)", falar_tempo(agora - self.geladeira_desde))
            self.geladeira_desde = None

        ligado = self._fogao_ligado(q)
        if ligado:
            if not self.fogao_desde:
                self.fogao_desde = agora
                log.info("fogão ligado")
            dur = agora - self.fogao_desde
            if dur > 8:  # chama confirmada (evita reflexo rápido)
                if dur > c["fogao_max_min"] * 60:
                    self._avisar("fogao_tempo", self.fogao_desde, intervalo_min=max(5, c["repetir_min"]))
                if agora - self.ultimo_mov > c["sem_ninguem_min"] * 60:
                    self._avisar("sem_ninguem", self.ultimo_mov)
                if saida:
                    self._avisar("saida", intervalo_min=1)
        elif ligado is False and self.fogao_manual is None:
            if self.fogao_desde:
                log.info("fogão desligado (ficou ligado %s)", falar_tempo(agora - self.fogao_desde))
            self.fogao_desde = None
        self.estado.cozinha = self.resumo()
