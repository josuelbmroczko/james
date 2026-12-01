"""Agenda: toca alarmes e avisa lembretes/cuidados na hora certa.
Roda inteira no Pi (funciona com o notebook desligado)."""
import datetime
import logging
import os
import subprocess
import tempfile
import threading
import time
import wave

import numpy as np

from dados import FMT
from estado import nomear_thread

log = logging.getLogger("agenda")

DURACAO_ALARME = 90  # segundos tocando se ninguém mandar parar


def _criar_som_alarme():
    caminho = os.path.join(tempfile.gettempdir(), "james_alarme.wav")
    taxa = 22050
    partes = []
    for freq in (880, 1175, 880, 1175):
        t = np.arange(int(taxa * 0.14)) / taxa
        env = np.minimum(1, np.minimum(t, 0.14 - t) * 60)
        partes += [np.sin(2 * np.pi * freq * t) * env * 0.45, np.zeros(int(taxa * 0.05))]
    onda = np.concatenate(partes)
    with wave.open(caminho, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes((onda * 32767).astype(np.int16).tobytes())
    return caminho


class Agenda(threading.Thread):
    def __init__(self, cfg, estado, dados, voz):
        super().__init__(daemon=True, name="agenda")
        self.cfg = cfg
        self.estado = estado
        self.dados = dados
        self.voz = voz
        self._parar = threading.Event()
        self.ultimo_tocado = None
        self.som = _criar_som_alarme()

    @property
    def tocando(self):
        return bool(self.estado.alarme)

    def parar(self):
        """Para o alarme que está tocando. Devolve True se havia um."""
        if not self.tocando:
            return False
        self._parar.set()
        return True

    def soneca(self, minutos=5):
        if not self.ultimo_tocado:
            return False
        self.parar()
        self.dados.adiar(self.ultimo_tocado["id"], minutos)
        return True

    def _contas_do_dia(self):
        """Uma vez por dia, a partir das 9h: avisa contas atrasadas, vencendo hoje e amanhã."""
        agora = datetime.datetime.now()
        if agora.hour < 9 or getattr(self, "_contas_avisadas", None) == agora.date():
            return
        self._contas_avisadas = agora.date()
        from financas import Financas
        avisos = Financas(self.dados).avisos_do_dia()
        if avisos:
            texto = "Bom dia! Sobre as contas: " + "; ".join(avisos) + "."
            log.info("aviso de contas: %s", texto)
            self.estado.set(aviso=texto, aviso_ate=time.time() + 600)
            self.voz.bip()
            time.sleep(0.4)
            self.voz.falar(texto)

    def run(self):
        nomear_thread("james-agenda")
        while True:
            try:
                self._contas_do_dia()
            except Exception as e:  # noqa: BLE001
                log.error("aviso de contas: %s", e)
            try:
                for lem in self.dados.vencidos():
                    self.ultimo_tocado = lem
                    atrasado = (datetime.datetime.now() - datetime.datetime.strptime(lem["quando"], FMT)).total_seconds()
                    self.dados.concluir(lem)
                    if lem["tipo"] == "alarme" and atrasado < 600:
                        self._alarme(lem)
                    else:
                        self._avisar(lem, atrasado)
            except Exception as e:  # noqa: BLE001
                log.error("agenda: %s", e)
            time.sleep(1)

    def _alarme(self, lem):
        texto = lem["texto"] if lem["texto"] not in ("alarme", "despertador", "timer") else ""
        log.info("ALARME tocando: %s", texto or "(sem texto)")
        self._parar.clear()
        self.estado.set(alarme=texto or "Alarme")
        fim = time.time() + DURACAO_ALARME
        disse = False
        try:
            while time.time() < fim and not self._parar.is_set():
                subprocess.run(["aplay", "-q", "-D", self.voz.alto_falante, self.som], check=False, timeout=10)
                if texto and not disse:
                    self.voz.falar(texto)
                    disse = True
                self._parar.wait(1.2)
        finally:
            self.estado.set(alarme="")
        log.info("alarme parado")

    def _avisar(self, lem, atrasado):
        rotulo = {"cuidado": "Hora do cuidado", "alarme": "Alarme"}.get(lem["tipo"], "Lembrete")
        texto = f"{rotulo}: {lem['texto']}."
        if atrasado > 600:
            hora = datetime.datetime.strptime(lem["quando"], FMT).strftime("%H:%M")
            texto = f"Você tinha um {rotulo.lower()} às {hora}: {lem['texto']}."
        log.info("aviso: %s", texto)
        self.estado.set(aviso=texto, aviso_ate=time.time() + 120)
        self.voz.bip()
        time.sleep(0.4)
        self.voz.falar(texto)
