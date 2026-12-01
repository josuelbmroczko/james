"""Baixa a voz brasileira do Piper (pt_BR faber, ~63 MB) do repositório oficial rhasspy."""
import os
import urllib.request

BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/faber/medium/"
NOMES = ["pt_BR-faber-medium.onnx", "pt_BR-faber-medium.onnx.json"]
PASTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vozes")

os.makedirs(PASTA, exist_ok=True)
for n in NOMES:
    destino = os.path.join(PASTA, n)
    if os.path.exists(destino) and os.path.getsize(destino) > 0:
        print("já existe:", n)
        continue
    print("baixando", n, "...")
    urllib.request.urlretrieve(BASE + n + "?download=true", destino + ".parcial")
    os.replace(destino + ".parcial", destino)
print("voz pronta em", PASTA)
