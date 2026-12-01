"""Câmera: vídeo ao vivo + detecção de movimento com fotos em sequência."""
import datetime
import logging
import os
import shutil
import threading
import time

import cv2

from estado import nomear_thread

# O OpenCV abre 4 threads por padrão; no Pi 3 elas brigam com o reconhecimento
# de voz. Com 1 thread a câmera usa ~1 núcleo e sobra o resto pra voz e tela.
cv2.setNumThreads(1)

log = logging.getLogger("camera")


class Camera(threading.Thread):
    def __init__(self, cfg, estado):
        super().__init__(daemon=True, name="camera")
        self.cfg = cfg
        self.estado = estado
        self.pasta = cfg["pasta_fotos"]
        os.makedirs(self.pasta, exist_ok=True)
        self.cond = threading.Condition()
        self.quadro = None   # último quadro (BGR)
        self.jpeg = None     # último quadro em JPEG (só quando alguém assiste)
        self._clientes = 0
        self._lock_cli = threading.Lock()
        self.ao_detectar = None  # callback opcional
        self.ao_limpar = None    # callback de limpeza (lixeira)
        self.estado.set(eventos_hoje=self._contar_eventos_hoje())

    # ---- clientes do vídeo ao vivo ----
    def entrar(self):
        with self._lock_cli:
            self._clientes += 1

    def sair(self):
        with self._lock_cli:
            self._clientes = max(0, self._clientes - 1)

    # ---- captura ----
    def _abrir(self):
        cap = cv2.VideoCapture(self.cfg["camera_indice"], cv2.CAP_V4L2)
        if not cap.isOpened():
            cap = cv2.VideoCapture(self.cfg["camera_indice"])
        if not cap.isOpened():
            return None
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.cfg["camera_largura"])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.cfg["camera_altura"])
        cap.set(cv2.CAP_PROP_FPS, self.cfg["camera_fps"])
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def run(self):
        nomear_thread("james-camera")
        c = self.cfg
        cap = None
        fundo = None
        seguidos = 0
        aquecimento = 0.0
        pasta_evento = None
        fotos_evento = 0
        fotos_rest = 0
        ultima_foto = 0.0
        evento_fim = 0.0
        ultima_limpeza = 0.0
        ultimo_jpeg = 0.0

        while True:
            if cap is None:
                cap = self._abrir()
                if cap is None:
                    if self.estado.camera_ok:
                        log.warning("câmera desconectada")
                    self.estado.set(camera_ok=False)
                    time.sleep(3)
                    continue
                log.info("câmera aberta")
                self.estado.set(camera_ok=True)
                fundo = None
                aquecimento = time.time() + 5  # auto-exposição estabilizar

            ok, q = cap.read()
            if not ok or q is None:
                cap.release()
                cap = None
                time.sleep(1)
                continue
            agora = time.time()

            # --- detecção de movimento (em imagem pequena, barato pro Pi 3) ---
            peq = cv2.cvtColor(cv2.resize(q, (160, 120)), cv2.COLOR_BGR2GRAY)
            peq = cv2.GaussianBlur(peq, (5, 5), 0)
            if fundo is None:
                fundo = peq.astype("float32")
            dif = cv2.absdiff(peq, cv2.convertScaleAbs(fundo))
            cv2.accumulateWeighted(peq, fundo, 0.05)
            _, mask = cv2.threshold(dif, c["movimento_limiar"], 255, cv2.THRESH_BINARY)
            frac = cv2.countNonZero(mask) / mask.size
            seguidos = seguidos + 1 if frac > c["movimento_area_min"] else 0
            movimento = seguidos >= c["movimento_quadros_seguidos"] and agora > aquecimento
            self.estado.movimento_agora = movimento

            # --- fotos em sequência ---
            if self.estado.vigilancia:
                if movimento:
                    if pasta_evento is None and agora - evento_fim > c["pausa_entre_eventos"]:
                        pasta_evento = self._nova_pasta_evento()
                        fotos_evento = 0
                        log.info("movimento! salvando em %s", pasta_evento)
                        self.estado.set(gravando_evento=True, ultimo_movimento=agora,
                                        eventos_hoje=self.estado.eventos_hoje + 1)
                        if self.ao_detectar:
                            threading.Thread(target=self.ao_detectar, daemon=True).start()
                    if pasta_evento is not None:
                        self.estado.ultimo_movimento = agora
                        fotos_rest = max(fotos_rest, min(c["fotos_por_evento"],
                                                         c["fotos_max_evento"] - fotos_evento))
                if pasta_evento is not None and fotos_rest > 0 and agora - ultima_foto >= c["intervalo_fotos"]:
                    fotos_evento += 1
                    fotos_rest -= 1
                    ultima_foto = agora
                    self._salvar(q, os.path.join(pasta_evento, f"{fotos_evento:04d}.jpg"))
                if pasta_evento is not None and fotos_rest <= 0:
                    pasta_evento = None
                    evento_fim = agora
                    self.estado.set(gravando_evento=False)
            elif pasta_evento is not None:
                pasta_evento, fotos_rest = None, 0
                self.estado.set(gravando_evento=False)

            # --- vídeo ao vivo (só codifica JPEG se alguém estiver assistindo) ---
            jpeg = None
            if self._clientes > 0 and agora - ultimo_jpeg >= 0.15:
                ok2, buf = cv2.imencode(".jpg", q, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok2:
                    jpeg = buf.tobytes()
                    ultimo_jpeg = agora
            with self.cond:
                self.quadro = q
                if jpeg is not None:
                    self.jpeg = jpeg
                self.cond.notify_all()

            if agora - ultima_limpeza > 3600:
                ultima_limpeza = agora
                self._limpar_antigas()
                if self.ao_limpar:
                    try:
                        self.ao_limpar()
                    except Exception as e:  # noqa: BLE001
                        log.warning("limpeza da lixeira: %s", e)

    # ---- fotos ----
    def _nova_pasta_evento(self):
        agora = datetime.datetime.now()
        p = os.path.join(self.pasta, agora.strftime("%Y-%m-%d"), agora.strftime("%H-%M-%S"))
        os.makedirs(p, exist_ok=True)
        return p

    @staticmethod
    def _salvar(q, caminho):
        img = q.copy()
        texto = datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        cv2.putText(img, texto, (10, img.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(img, texto, (10, img.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.imwrite(caminho, img, [cv2.IMWRITE_JPEG_QUALITY, 85])

    def tirar_foto(self):
        with self.cond:
            q = None if self.quadro is None else self.quadro.copy()
        if q is None:
            return None
        agora = datetime.datetime.now()
        dia = os.path.join(self.pasta, agora.strftime("%Y-%m-%d"))
        os.makedirs(dia, exist_ok=True)
        caminho = os.path.join(dia, agora.strftime("manual_%H-%M-%S.jpg"))
        self._salvar(q, caminho)
        log.info("foto manual: %s", caminho)
        return caminho

    def jpeg_atual(self):
        with self.cond:
            q = None if self.quadro is None else self.quadro.copy()
        if q is None:
            return None
        ok, buf = cv2.imencode(".jpg", q, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return buf.tobytes() if ok else None

    def _contar_eventos_hoje(self):
        p = os.path.join(self.pasta, datetime.date.today().strftime("%Y-%m-%d"))
        if not os.path.isdir(p):
            return 0
        return sum(1 for n in os.listdir(p) if os.path.isdir(os.path.join(p, n)))

    def _limpar_antigas(self):
        limite = datetime.date.today() - datetime.timedelta(days=self.cfg["dias_guardar_fotos"])
        for nome in os.listdir(self.pasta):
            try:
                d = datetime.datetime.strptime(nome, "%Y-%m-%d").date()
            except ValueError:
                continue
            if d < limite:
                shutil.rmtree(os.path.join(self.pasta, nome), ignore_errors=True)
                log.info("fotos antigas apagadas: %s", nome)
        if datetime.datetime.now().hour == 0:
            self.estado.set(eventos_hoje=self._contar_eventos_hoje())

    # ---- galeria ----
    def listar_dias(self):
        return sorted((n for n in os.listdir(self.pasta)
                       if len(n) == 10 and n[4] == "-" and n[7] == "-"
                       and os.path.isdir(os.path.join(self.pasta, n))), reverse=True)

    def listar_dia(self, dia):
        base = os.path.join(self.pasta, os.path.basename(dia))
        if not os.path.isdir(base):
            return []
        itens = []
        for nome in sorted(os.listdir(base), reverse=True):
            p = os.path.join(base, nome)
            if os.path.isdir(p):
                fotos = sorted(f for f in os.listdir(p) if f.endswith(".jpg"))
                itens.append({"hora": nome.replace("-", ":"), "tipo": "movimento",
                              "fotos": [f"{dia}/{nome}/{f}" for f in fotos]})
            elif nome.endswith(".jpg"):
                hora = nome[len("manual_"):-4].replace("-", ":") if nome.startswith("manual_") else nome
                itens.append({"hora": hora, "tipo": "manual", "fotos": [f"{dia}/{nome}"]})
        itens.sort(key=lambda i: i["hora"], reverse=True)
        return itens
