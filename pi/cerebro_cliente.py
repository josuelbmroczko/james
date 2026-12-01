"""Conversa com o cérebro que roda no notebook. O notebook anuncia o próprio
endereço por broadcast UDP, então não precisa configurar IP."""
import logging
import socket
import threading
import time

import requests

log = logging.getLogger("cerebro")


class Cerebro:
    def __init__(self, cfg, estado):
        self.fixo = cfg["cerebro_url"].rstrip("/")
        self.url = self.fixo or None
        self.visto = 0.0
        self.estado = estado
        self.porta = cfg["porta_descoberta"]
        threading.Thread(target=self._escutar, daemon=True).start()
        threading.Thread(target=self._verificar, daemon=True).start()

    @property
    def online(self):
        return self.estado.cerebro_online and self.url is not None

    def _escutar(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", self.porta))
        while True:
            try:
                dados, (ip, _) = s.recvfrom(256)
                msg = dados.decode(errors="ignore")
                if not msg.startswith("JAMES-CEREBRO:"):
                    continue
                novo = f"http://{ip}:{int(msg.split(':', 1)[1])}"
                if not self.fixo and novo != self.url:
                    log.info("cérebro encontrado em %s", novo)
                    self.url = novo
                self.visto = time.time()
            except Exception as e:  # noqa: BLE001
                log.debug("descoberta: %s", e)

    def _verificar(self):
        while True:
            online = False
            if self.fixo:
                try:
                    online = requests.get(self.fixo + "/saude", timeout=3).ok
                except requests.RequestException:
                    online = False
            elif self.url:
                online = time.time() - self.visto < 12
            if online != self.estado.cerebro_online:
                log.info("cérebro %s", "ONLINE" if online else "offline")
            self.estado.set(cerebro_online=online)
            time.sleep(10 if self.fixo else 3)

    def transcrever(self, wav_bytes):
        r = requests.post(self.url + "/transcrever", data=wav_bytes,
                          headers={"Content-Type": "audio/wav"}, timeout=40)
        r.raise_for_status()
        return r.json().get("texto", "").strip()

    def conversar(self, texto, contexto):
        r = requests.post(self.url + "/conversar",
                          json={"texto": texto, "contexto": contexto}, timeout=120)
        r.raise_for_status()
        return r.json()

    def entender(self, texto, contexto, habilidades=None):
        r = requests.post(self.url + "/entender",
                          json={"texto": texto, "contexto": contexto, "habilidades": habilidades or []}, timeout=120)
        r.raise_for_status()
        return r.json()

    def programar(self, descricao, codigo_anterior=None, erro=None, existentes=None):
        r = requests.post(self.url + "/programar", timeout=300, json={
            "descricao": descricao, "codigo_anterior": codigo_anterior, "erro": erro,
            "existentes": existentes or []})
        r.raise_for_status()
        return r.json().get("codigo", "")

    def falar(self, texto):
        r = requests.post(self.url + "/falar", json={"texto": texto}, timeout=40)
        if r.ok and r.content:
            return r.content
        return None
