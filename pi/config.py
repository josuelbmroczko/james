"""Configuração do James. Para mudar algo, crie/edite config.json nesta pasta
(só as chaves que quiser trocar) e reinicie: sudo systemctl restart james"""
import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
ARQUIVO = os.path.join(BASE, "config.json")

PADRAO = {
    "nome": "James",
    # Palavras que o reconhecedor offline pode "ouvir" quando você diz James.
    # Só as que existem no vocabulário do modelo são usadas. Rode
    # `python james.py --testar-voz` para ver o que ele entende e adicione aqui.
    "palavras_ativacao": ["james", "jeims", "djeims", "jaime", "jeans", "jaimes"],

    # Câmera
    "camera_indice": 0,
    "camera_largura": 640,
    "camera_altura": 480,
    "camera_fps": 10,

    # Vigilância / movimento
    "vigilancia_ligada": True,
    "movimento_limiar": 25,          # diferença de brilho (0-255) que conta como mudança
    "movimento_area_min": 0.012,     # fração da imagem que precisa mudar (1,2%)
    "movimento_quadros_seguidos": 3, # evita disparo por ruído
    "fotos_por_evento": 12,          # continua gravando 3 s depois do último movimento
    "fotos_max_evento": 240,         # vídeo de no máximo 60 s
    "intervalo_fotos": 0.25,         # 4 fotos por segundo = parece um vídeo
    "pausa_entre_eventos": 2,
    "falar_movimento": False,        # James avisa em voz alta quando detectar movimento
    "pasta_fotos": os.path.expanduser("~/fotos"),
    "dias_guardar_fotos": 14,

    # Cérebro (notebook). Vazio = descobre sozinho pelo Wi-Fi.
    "cerebro_url": "",
    "porta_descoberta": 50505,

    # Painel web
    "porta_web": 80,
    "senha_web": "",                 # se preencher, o painel pede usuário "james" + essa senha

    # Áudio
    "modelo_vosk": os.path.join(BASE, "modelos", "vosk-pt"),
    "microfone": "",                 # parte do nome do dispositivo; vazio = automático
    "alto_falante": "",              # ex.: "plughw:CARD=Headphones,DEV=0"; vazio = automático
    "voz_offline": "pt-br",

    "tela": True,
}


def carregar():
    cfg = dict(PADRAO)
    if os.path.exists(ARQUIVO):
        with open(ARQUIVO, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def salvar_chave(chave, valor):
    dados = {}
    if os.path.exists(ARQUIVO):
        with open(ARQUIVO, encoding="utf-8") as f:
            dados = json.load(f)
    dados[chave] = valor
    with open(ARQUIVO, "w", encoding="utf-8") as f:
        json.dump(dados, f, indent=2, ensure_ascii=False)
