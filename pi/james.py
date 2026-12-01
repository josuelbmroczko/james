#!/usr/bin/env python3
"""James — assistente de voz + câmera de segurança para Raspberry Pi."""
import argparse
import logging
import sys

from agenda import Agenda
from camera import Camera
from dados import Dados
from cerebro_cliente import Cerebro
from comandos import Comandos
from cozinha import Cozinha
from config import carregar
from estado import Estado, nomear_thread
from habilidades import Habilidades
from planilha import Planilha
from voz import Voz


def main():
    p = argparse.ArgumentParser(description="James")
    p.add_argument("--testar-voz", action="store_true", help="mostra o que o microfone entende")
    p.add_argument("--sem-tela", action="store_true")
    p.add_argument("--porta", type=int, help="porta do painel web")
    a = p.parse_args()

    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(name)-8s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    cfg = carregar()
    estado = Estado(cfg)
    cerebro = Cerebro(cfg, estado)
    camera = Camera(cfg, estado)
    voz = Voz(cfg, estado, cerebro)
    dados = Dados()
    agenda = Agenda(cfg, estado, dados, voz)
    comandos = Comandos(cfg, estado, camera, cerebro, dados, agenda)
    comandos.acoes.habilidades = Habilidades()
    comandos.acoes.cerebro = cerebro
    comandos.acoes.falar = voz.falar
    voz.comandos = comandos
    cozinha = Cozinha(cfg, estado, camera, voz)
    voz.cozinha = cozinha
    comandos.acoes.cozinha = cozinha

    if a.testar_voz:
        try:
            voz.testar()
        except KeyboardInterrupt:
            pass
        return

    if cfg["falar_movimento"]:
        camera.ao_detectar = lambda: voz.falar("Movimento detectado.")

    camera.ao_limpar = comandos.acoes.esvaziar_lixeira
    camera.start()
    voz.start()
    agenda.start()
    cozinha.start()
    planilha = Planilha(cfg, estado, dados)
    planilha.start()
    if cfg["tela"] and not a.sem_tela:
        from tela import Tela
        Tela(cfg, estado, camera).start()

    from web import criar_app
    nomear_thread("james-web")
    porta = a.porta or cfg["porta_web"]
    logging.getLogger("james").info("painel web na porta %d", porta)
    criar_app(cfg, estado, camera, voz, comandos, dados, cozinha, planilha).run(host="0.0.0.0", port=porta, threaded=True)


if __name__ == "__main__":
    main()
