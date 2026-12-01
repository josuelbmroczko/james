"""Rosto do James no monitor HDMI (pygame direto no KMS, sem área de trabalho)."""
import datetime
import logging
import math
import os
import random
import threading
import time

from estado import nomear_thread

log = logging.getLogger("tela")

CORES = {
    "iniciando": (90, 90, 110),
    "ocioso": (70, 160, 255),
    "ouvindo": (60, 230, 140),
    "pensando": (255, 200, 60),
    "falando": (90, 220, 255),
}
FUNDO = (8, 10, 18)


class Tela(threading.Thread):
    def __init__(self, cfg, estado, camera):
        super().__init__(daemon=True, name="tela")
        self.cfg = cfg
        self.estado = estado
        self.camera = camera

    def run(self):
        nomear_thread("james-tela")
        os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
        try:
            import pygame
            pygame.display.init()
            pygame.font.init()
            info = pygame.display.Info()
            rw, rh = info.current_w or 1280, info.current_h or 720
            lw = 800
            lh = int(lw * rh / rw)
            try:
                tela = pygame.display.set_mode((lw, lh), pygame.FULLSCREEN | pygame.SCALED)
            except pygame.error:
                tela = pygame.display.set_mode((rw, rh), pygame.FULLSCREEN)
            pygame.mouse.set_visible(False)
        except Exception as e:  # noqa: BLE001
            log.warning("sem monitor (%s) — seguindo sem tela", e)
            return
        log.info("tela %sx%s", *tela.get_size())
        try:
            self._loop(pygame, tela)
        except Exception as e:  # noqa: BLE001
            log.error("tela parou: %s", e)

    def _loop(self, pygame, tela):
        import cv2
        W, H = tela.get_size()
        f_rel = pygame.font.Font(None, int(H * 0.13))
        f_med = pygame.font.Font(None, int(H * 0.065))
        f_peq = pygame.font.Font(None, int(H * 0.05))
        clock = pygame.time.Clock()
        prox_piscar = time.time() + random.uniform(2, 6)
        piscar_ate = 0.0
        prev, prox_prev = None, 0.0
        olhar = 0.0

        def texto(fonte, s, cor, pos, ancora="topleft"):
            img = fonte.render(s, True, cor)
            r = img.get_rect(**{ancora: pos})
            tela.blit(img, r)
            return r

        def cortar(fonte, s, larg):
            if fonte.size(s)[0] <= larg:
                return s
            while s and fonte.size(s + "...")[0] > larg:
                s = s[:-1]
            return s + "..."

        video = {"chave": None, "i": 0, "prox": 0.0, "img": None}

        def desenhar_lista(v):
            texto(f_med, cortar(f_med, v["titulo"], W * 0.9), (230, 235, 245), (W * 0.05, H * 0.05))
            pygame.draw.line(tela, (50, 60, 85), (W * 0.05, H * 0.15), (W * 0.95, H * 0.15), 2)
            y = H * 0.19
            for i, linha in enumerate(v["linhas"]):
                n = v["inicio"] + i + 1
                texto(f_med, f"{n}", (70, 160, 255), (W * 0.09, y), "topright")
                texto(f_med, cortar(f_med, linha, W * 0.82), (220, 225, 240), (W * 0.12, y))
                y += f_med.get_height() * 1.25
            rodape = 'diga "abre o número" ou "apaga o número"'
            if v["paginas"] > 1:
                rodape = f'página {v["pagina"] + 1} de {v["paginas"]}  -  "próximo" / "anterior"  -  ' + rodape
            texto(f_peq, rodape, (120, 130, 150), (W / 2, H * 0.95), "midbottom")

        def desenhar_video(v):
            frames = v["frames"]
            chave = (v["titulo"], len(frames))
            if video["chave"] != chave:
                video.update(chave=chave, i=0, prox=0.0, img=None)
            if t >= video["prox"] and frames:
                try:
                    img = pygame.image.load(frames[video["i"] % len(frames)])
                    area_h = H * 0.84
                    esc = min(W * 0.96 / img.get_width(), area_h / img.get_height())
                    video["img"] = pygame.transform.smoothscale(img.convert(), (int(img.get_width() * esc), int(img.get_height() * esc)))
                except Exception:  # noqa: BLE001  (foto apagada no meio)
                    video["img"] = None
                video["i"] += 1
                pausa = 1.5 if video["i"] % len(frames) == 0 else 1.0 / v.get("fps", 4)
                video["prox"] = t + pausa
            if video["img"] is not None:
                tela.blit(video["img"], video["img"].get_rect(midtop=(W / 2, H * 0.02)))
            pos = (video["i"] - 1) % max(1, len(frames)) + 1
            texto(f_peq, cortar(f_peq, v["titulo"], W * 0.6), (230, 235, 245), (W * 0.03, H * 0.97), "bottomleft")
            texto(f_peq, f"{pos}/{len(frames)}  -  próximo / anterior / apaga esse / fecha",
                  (130, 140, 160), (W * 0.97, H * 0.97), "bottomright")

        while True:
            for _ in pygame.event.get():
                pass
            t = time.time()
            e = self.estado
            modo = e.modo
            cor = CORES.get(modo, CORES["ocioso"])
            tela.fill(FUNDO)

            # alarme tocando: tela inteira piscando
            if e.alarme:
                if int(t * 2) % 2 == 0:
                    tela.fill((90, 15, 20))
                texto(f_rel, datetime.datetime.now().strftime("%H:%M"), (255, 255, 255), (W / 2, H * 0.3), "center")
                texto(f_med, cortar(f_med, e.alarme, W * 0.9), (255, 220, 220), (W / 2, H * 0.55), "center")
                texto(f_peq, 'diga "para" ou "soneca"', (255, 180, 180), (W / 2, H * 0.75), "center")
                pygame.display.flip()
                clock.tick(8)
                continue

            # lista ou vídeo pedido por voz
            v = e.tela
            if v and t > e.tela_ate:
                e.set(tela=None)
                v = None
            if v:
                if v.get("tipo") == "video":
                    desenhar_video(v)
                    pygame.display.flip()
                    clock.tick(max(12, int(v.get("fps", 10)) + 4))
                else:
                    desenhar_lista(v)
                    pygame.display.flip()
                    clock.tick(4)
                continue
            video["chave"] = None

            # piscar
            if t > prox_piscar:
                piscar_ate = t + 0.13
                prox_piscar = t + random.uniform(2.5, 7)
            fator = 0.1 if t < piscar_ate else 1.0

            # para onde olha
            if modo == "pensando":
                alvo = math.sin(t * 2.2) * 0.6
            elif e.movimento_agora:
                alvo = math.sin(t * 5) * 0.3
            else:
                alvo = 0.0
            olhar += (alvo - olhar) * 0.2

            ow, oh = W * 0.13, H * 0.30 * (1.15 if modo == "ouvindo" else 1.0)
            cy = H * 0.40
            for cx in (W * 0.35, W * 0.65):
                x = cx + olhar * W * 0.04
                h = max(6, oh * fator)
                brilho = tuple(int(c * 0.25) for c in cor)
                pygame.draw.rect(tela, brilho, pygame.Rect(x - ow / 2 - 8, cy - h / 2 - 8, ow + 16, h + 16),
                                 border_radius=int(ow * 0.45))
                pygame.draw.rect(tela, cor, pygame.Rect(x - ow / 2, cy - h / 2, ow, h),
                                 border_radius=int(ow * 0.4))

            # boca
            bw = W * 0.18
            if modo == "falando":
                bh = H * (0.02 + 0.06 * abs(math.sin(t * 11)) * abs(math.sin(t * 3.7 + 1)))
            else:
                bh = H * 0.012
            pygame.draw.rect(tela, cor, pygame.Rect(W / 2 - bw / 2, H * 0.66 - bh / 2, bw, bh),
                             border_radius=int(H * 0.01))

            # relógio e data
            agora = datetime.datetime.now()
            texto(f_rel, agora.strftime("%H:%M"), (220, 225, 240), (W * 0.03, H * 0.03))
            texto(f_peq, agora.strftime("%d/%m/%Y"), (130, 140, 160), (W * 0.035, H * 0.03 + f_rel.get_height()))

            # indicadores
            y = H * 0.04
            for rotulo, ligado, cor_on in (("cérebro", e.cerebro_online, (60, 230, 140)),
                                           ("vigilância", e.vigilancia, (60, 230, 140)),
                                           ("câmera", e.camera_ok, (60, 230, 140))):
                r = texto(f_peq, rotulo, (170, 175, 190), (W * 0.95, y), "topright")
                pygame.draw.circle(tela, cor_on if ligado else (80, 80, 90),
                                   (int(r.left - H * 0.025), int(r.centery)), int(H * 0.012))
                y += f_peq.get_height() * 1.15
            if e.gravando_evento and int(t * 2) % 2 == 0:
                r = texto(f_med, "REC", (255, 70, 70), (W * 0.95, y + 4), "topright")
                pygame.draw.circle(tela, (255, 70, 70), (int(r.left - H * 0.03), int(r.centery)), int(H * 0.017))

            # conversa
            larg = W * 0.92
            if e.aviso and t < e.aviso_ate:
                caixa = pygame.Rect(W * 0.04, H * 0.03, W * 0.6, H * 0.13)
                pygame.draw.rect(tela, (60, 45, 10), caixa, border_radius=12)
                pygame.draw.rect(tela, (255, 200, 60), caixa, 2, border_radius=12)
                texto(f_peq, cortar(f_peq, e.aviso, caixa.width - 20), (255, 225, 150), caixa.center, "center")
            if e.conversando:
                texto(f_peq, 'modo conversa  -  diga "tchau" para sair', (60, 230, 140), (W / 2, H * 0.70), "center")
            if e.ouvido:
                texto(f_med, cortar(f_med, "você: " + e.ouvido, larg), (150, 160, 180), (W * 0.04, H * 0.76))
            if e.resposta:
                texto(f_med, cortar(f_med, "James: " + e.resposta, larg), (230, 235, 245), (W * 0.04, H * 0.76 + f_med.get_height() * 1.2))
            elif modo == "ouvindo":
                texto(f_med, "estou ouvindo...", cor, (W * 0.04, H * 0.76 + f_med.get_height() * 1.2))

            # miniatura da câmera
            if t > prox_prev:
                prox_prev = t + 1.0
                q = self.camera.quadro
                if q is not None:
                    pw = int(W * 0.2)
                    ph = int(pw * q.shape[0] / q.shape[1])
                    rgb = cv2.cvtColor(cv2.resize(q, (pw, ph)), cv2.COLOR_BGR2RGB)
                    prev = pygame.image.frombuffer(rgb.tobytes(), (pw, ph), "RGB")
                else:
                    prev = None
            if prev is not None:
                pr = prev.get_rect(bottomright=(W * 0.97, H * 0.72))
                tela.blit(prev, pr)
                pygame.draw.rect(tela, (255, 70, 70) if e.movimento_agora else (50, 55, 70), pr.inflate(4, 4), 2)

            pygame.display.flip()
            clock.tick(8)
