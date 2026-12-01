"""Executa UMA habilidade num processo separado e isolado.
Uso (interno): python3 -I habilidade_runner.py <arquivo.py> <pedido>
Saída: uma linha JSON {"ok": bool, "falar": str, "titulo": str, "linhas": [...], "erro": str}

A habilidade só enxerga o objeto `james` abaixo (internet só leitura, um
cantinho de memória só dela, data/hora). Não tem open(), os, subprocess...
isso é barrado antes, na validação, e o processo ainda roda com limites."""
import builtins
import datetime
import json
import os
import sys
import traceback

MAX_TEXTO = 100_000

# Módulos que uma habilidade pode importar (nada que mexa em arquivo, rede crua ou sistema).
PERMITIDOS = {"math", "random", "datetime", "json", "re", "time", "statistics", "string",
              "itertools", "collections", "unicodedata", "calendar", "textwrap", "functools"}
PROIBIDOS = {"open", "eval", "exec", "compile", "input", "breakpoint", "exit", "quit", "help",
             "globals", "locals", "vars", "memoryview", "setattr", "delattr", "getattr", "dir"}


def _importar(nome, globais=None, locais=None, fromlist=(), level=0):
    if level or nome not in PERMITIDOS:
        raise ImportError(f"módulo não permitido numa habilidade: {nome}")
    return __import__(nome, globais, locais, fromlist, 0)


def builtins_seguros():
    seguros = {k: getattr(builtins, k) for k in dir(builtins) if not k.startswith("_") and k not in PROIBIDOS}
    seguros["__import__"] = _importar
    seguros["__build_class__"] = builtins.__build_class__
    return seguros


class James:
    def __init__(self, arquivo, pedido):
        self.pedido = pedido
        self._dados_arq = os.path.splitext(arquivo)[0] + ".dados.json"
        try:
            with open(self._dados_arq, encoding="utf-8") as f:
                self._dados = json.load(f)
        except (OSError, ValueError):
            self._dados = {}

    # ---- internet (só leitura) ----
    def http_get(self, url, params=None):
        import requests
        if not str(url).startswith(("http://", "https://")):
            raise ValueError("só http/https")
        r = requests.get(url, params=params, timeout=8, headers={"User-Agent": "james-assistente/1.0"})
        r.raise_for_status()
        return r.text[:MAX_TEXTO]

    def http_json(self, url, params=None):
        return json.loads(self.http_get(url, params))

    @staticmethod
    def codificar_url(texto):
        from urllib.parse import quote
        return quote(str(texto))

    # ---- tempo ----
    def agora(self):
        return datetime.datetime.now()

    # ---- memória própria da habilidade ----
    def ler(self, chave, padrao=None):
        return self._dados.get(str(chave), padrao)

    def guardar(self, chave, valor):
        self._dados[str(chave)] = valor
        texto = json.dumps(self._dados, ensure_ascii=False)
        if len(texto) > 500_000:
            raise ValueError("memória da habilidade cheia")
        with open(self._dados_arq, "w", encoding="utf-8") as f:
            f.write(texto)


def main():
    arquivo, pedido = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""
    saida = {"ok": False, "falar": "", "titulo": "", "linhas": [], "erro": ""}
    try:
        with open(arquivo, encoding="utf-8") as f:
            codigo = f.read()
        escopo = {"__name__": "habilidade", "__builtins__": builtins_seguros()}
        exec(compile(codigo, arquivo, "exec"), escopo)  # código já validado pelo Pi
        r = escopo["executar"](pedido, James(arquivo, pedido))
        if isinstance(r, dict):
            saida["falar"] = str(r.get("falar", ""))[:800]
            saida["titulo"] = str(r.get("titulo", ""))[:80]
            saida["linhas"] = [str(x)[:120] for x in (r.get("linhas") or [])][:40]
        else:
            saida["falar"] = str(r if r is not None else "")[:800]
        saida["ok"] = True
    except Exception as e:  # noqa: BLE001
        tb = traceback.extract_tb(sys.exc_info()[2])
        linha = next((f.lineno for f in reversed(tb) if f.filename == arquivo), None)
        saida["erro"] = f"{type(e).__name__}: {e}" + (f" (linha {linha})" if linha else "")
    print(json.dumps(saida))  # ASCII puro: nunca dá problema de acentuação entre processos


if __name__ == "__main__":
    main()
