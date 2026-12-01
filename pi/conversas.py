"""Diário de conversas: tudo que o James ouviu e respondeu, pra revisar e melhorar.
Fica em ~/james/conversas.jsonl (uma linha JSON por fala). Arquivo pequeno:
quando passa de 5 MB, guarda só a metade mais nova."""
import json
import os
import threading
import time

from config import BASE

ARQ = os.path.join(BASE, "conversas.jsonl")
LIMITE = 5 * 2**20
_lock = threading.Lock()


def registrar(**campos):
    campos = {"ts": round(time.time(), 1), **{k: v for k, v in campos.items() if v not in (None, "", [], {})}}
    linha = json.dumps(campos, ensure_ascii=False)
    with _lock:
        try:
            with open(ARQ, "a", encoding="utf-8") as f:
                f.write(linha + "\n")
            if os.path.getsize(ARQ) > LIMITE:
                with open(ARQ, encoding="utf-8") as f:
                    linhas = f.readlines()
                with open(ARQ, "w", encoding="utf-8") as f:
                    f.writelines(linhas[len(linhas) // 2:])
        except OSError:
            pass


def ultimas(n=200, so_james=False):
    with _lock:
        try:
            with open(ARQ, encoding="utf-8") as f:
                linhas = f.readlines()[-max(n * 4, 400):]
        except OSError:
            return []
    itens = []
    for ln in linhas:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if so_james and not d.get("para_james"):
            continue
        itens.append(d)
    return itens[-n:]
