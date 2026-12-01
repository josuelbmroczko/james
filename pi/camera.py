"""Câmera: vídeo ao vivo + vídeos de movimento.

Vídeo de movimento = sequência de fotos a ~10 por segundo, começando 1 s ANTES
do movimento (pré-gravação) e terminando 3 s depois que tudo para. As fotos são
gravadas por uma thread separada, pra a câmera nunca perder quadro."""
import collections
import datetime
import json
import logging
import os
import queue
import shutil
import threading
import time

import cv2

from estado import nomear_thread

# O OpenCV abre 4 threads por padrão; no Pi 3 elas brigam com o reconhecimento
# de voz. Com 1 thread a câmera usa ~1 núcleo e sobra o resto pra voz e tela.
cv2.setNumThreads(1)

log = logging.getLogger("camera")


class Gravador(threading.Thread):
    """Grava os JPEGs em segundo plano (imwrite é o que mais pesa)."""

    def __init__(self, qualidade):
        super().__init__(daemon=True, name="gravador")
        self.fila = queue.Queue(maxsize=40)
        self.qualidade = qualidade
        self.perdidos = 0

    def gravar(self, quadro, caminho, ts):
        try:
            self.fila.put_nowait((quadro, caminho, ts))
            return True
        except queue.Full:
            self.perdidos += 1
            return False

    def run(self):
        nomear_thread("james-gravador")
        while True:
            item = self.fila.get()
            if callable(item):  # tarefa de fim de evento (ex.: escrever info.json)
                try:
                    item()
                except Exception as e:  # noqa: BLE001
                    log.warning("gravador: %s", e)
                continue
            q, caminho, ts = item
            texto = datetime.datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S")
            cv2.putText(q, texto, (10, q.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3, cv2.LINE_AA)
            cv2.putText(q, texto, (10, q.shape[0] - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
            cv2.imwrite(caminho, q, [cv2.IMWRITE_JPEG_QUALITY, self.qualidade])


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
        self.gravador = Gravador(cfg.get("video_qualidade", 80))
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
        # rede elétrica do Brasil é 60 Hz (a webcam vinha em 50 Hz = imagem tremendo)
        hz = {50: 1, 60: 2}.get(self.cfg.get("camera_rede_hz", 60), 2)
        try:
            import subprocess
            subprocess.run(["v4l2-ctl", "-d", f"/dev/video{self.cfg['camera_indice']}",
                            "-c", f"power_line_frequency={hz}"], capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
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
        self.gravador.start()
        c = self.cfg
        intervalo = 1.0 / max(1.0, float(c.get("video_fps", 10)))
        pre = collections.deque(maxlen=max(1, int(c.get("video_pre_s", 1.0) / intervalo)))
        cap = None
        fundo = None
        seguidos = 0
        aquecimento = 0.0
        evento = None            # {"pasta", "n", "inicio", "ultimo_mov"}
        ultima_amostra = 0.0
        evento_fim = 0.0
        ultima_limpeza = 0.0
        ultimo_jpeg = 0.0
        quadros, t_fps = 0, time.time()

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
            quadros += 1
            if agora - t_fps >= 30:
                self.estado.set(camera_fps=round(quadros / (agora - t_fps), 1))
                quadros, t_fps = 0, agora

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

            # --- vídeo de movimento ---
            amostra = agora - ultima_amostra >= intervalo * 0.95
            if amostra:
                ultima_amostra = agora
            if self.estado.vigilancia:
                if movimento and evento is None and agora - evento_fim > c["pausa_entre_eventos"]:
                    evento = {"pasta": self._nova_pasta_evento(), "n": 0, "inicio": agora, "ultimo_mov": agora}
                    log.info("movimento! gravando vídeo em %s", evento["pasta"])
                    self.estado.set(gravando_evento=True, ultimo_movimento=agora,
                                    eventos_hoje=self.estado.eventos_hoje + 1)
                    for ts_pre, q_pre in pre:  # o segundo ANTES do movimento
                        self._quadro_evento(evento, q_pre, ts_pre)
                    pre.clear()
                    if self.ao_detectar:
                        threading.Thread(target=self.ao_detectar, daemon=True).start()
                if evento is not None:
                    if movimento:
                        evento["ultimo_mov"] = agora
                        self.estado.ultimo_movimento = agora
                    if amostra:
                        self._quadro_evento(evento, q.copy(), agora)
                    if (agora - evento["ultimo_mov"] > c.get("video_pos_s", 3.0)
                            or agora - evento["inicio"] > c.get("video_max_s", 60)):
                        self._fechar_evento(evento, agora)
                        evento, evento_fim = None, agora
                        self.estado.set(gravando_evento=False)
                elif amostra:
                    pre.append((agora, q.copy()))
            elif evento is not None:
                self._fechar_evento(evento, agora)
                evento = None
                self.estado.set(gravando_evento=False)

            # --- vídeo ao vivo (só codifica JPEG se alguém estiver assistindo) ---
            jpeg = None
            if self._clientes > 0 and agora - ultimo_jpeg >= 0.1:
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

    def _quadro_evento(self, evento, q, ts):
        evento["n"] += 1
        evento.setdefault("t0", ts)
        evento["t1"] = ts
        self.gravador.gravar(q, os.path.join(evento["pasta"], f"{evento['n']:04d}.jpg"), ts)

    def _fechar_evento(self, ev, agora):
        dur = max(0.1, ev.get("t1", agora) - ev.get("t0", ev["inicio"]))
        info = {"fps": round(max(1, ev["n"] - 1) / dur, 2) if ev["n"] > 1 else 10,
                "duracao": round(dur, 1), "quadros": ev["n"]}

        def escrever():
            with open(os.path.join(ev["pasta"], "info.json"), "w") as f:
                json.dump(info, f)
        self.gravador.fila.put(escrever)  # depois de todas as fotos do evento
        log.info("vídeo pronto: %d quadros, %.1f s (%.1f fps)%s", ev["n"], dur, info["fps"],
                 f", {self.gravador.perdidos} perdidos" if self.gravador.perdidos else "")
        self.gravador.perdidos = 0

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
                fps = 4.0  # vídeos antigos (antes da pré-gravação) eram 4 fotos/s
                try:
                    with open(os.path.join(p, "info.json")) as f:
                        fps = float(json.load(f).get("fps", fps))
                except (OSError, ValueError):
                    pass
                itens.append({"hora": nome.replace("-", ":"), "tipo": "movimento", "fps": fps,
                              "duracao": round(len(fotos) / fps, 1),
                              "fotos": [f"{dia}/{nome}/{f}" for f in fotos]})
            elif nome.endswith(".jpg"):
                hora = nome[len("manual_"):-4].replace("-", ":") if nome.startswith("manual_") else nome
                itens.append({"hora": hora, "tipo": "manual", "fotos": [f"{dia}/{nome}"]})
        itens.sort(key=lambda i: i["hora"], reverse=True)
        return itens
