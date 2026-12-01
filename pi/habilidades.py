"""Habilidades que o James cria pra si mesmo.

Cada habilidade é um arquivo em habilidades/<nome>.py:

    NOME = "clima_curitiba"
    DESCRICAO = "Diz a previsão do tempo de Curitiba"
    GATILHOS = ["clima", "previsão do tempo", "vai chover"]
    def executar(pedido, james):
        ...
        return "texto que o James fala"      # ou {"falar": ..., "titulo": ..., "linhas": [...]}

Segurança (o código é escrito por uma IA, então nada é confiável de cara):
 1. validação estática: só módulos permitidos, sem open/eval/exec, sem atributos "_"
 2. roda num processo separado, sem as funções perigosas do Python, com limite de
    memória, CPU, tempo e tamanho de arquivo
 3. só é instalada depois que o dono diz "sim"
"""
import ast
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata

from config import BASE

log = logging.getLogger("habilidades")

PASTA = os.path.join(BASE, "habilidades")
RUNNER = os.path.join(BASE, "habilidade_runner.py")
PERMITIDOS = {"math", "random", "datetime", "json", "re", "time", "statistics", "string",
              "itertools", "collections", "unicodedata", "calendar", "textwrap", "functools"}
NOMES_PROIBIDOS = {"open", "eval", "exec", "compile", "input", "breakpoint", "exit", "quit", "help",
                   "globals", "locals", "vars", "memoryview", "setattr", "delattr", "getattr", "dir",
                   "__import__", "os", "sys", "subprocess", "socket", "shutil", "ctypes", "importlib",
                   "builtins", "pickle", "marshal"}
TEMPO_MAX = 25
PALAVRAS_FRACAS = {"como", "quanto", "quanta", "hoje", "agora", "esta", "qual", "quais", "voce", "minha",
                   "meus", "minhas", "fazer", "dizer", "fala", "falar", "mostra", "mostrar", "quero",
                   "saber", "sobre", "para", "isso", "aqui", "ainda", "pode", "vale", "valendo", "atual",
                   # palavras dos comandos do próprio James: nunca ativam habilidade sozinhas
                   "lembrete", "lembretes", "tela", "lista", "listas", "video", "videos", "foto", "fotos",
                   "alarme", "alarmes", "agenda", "tarefa", "tarefas", "nota", "notas", "anotacao", "anotacoes",
                   "vigilancia", "camera", "habilidade", "compras", "gastei", "gasto", "gastos", "conta", "contas",
                   "dinheiro", "reais", "sincronizar", "inicio", "volta", "fecha"}
# frases que indicam que a habilidade "rodou" mas na verdade falhou por dentro
FALHA_DISFARCADA = re.compile(r"\berro\b|\berror\b|exception|traceback|keyerror|typeerror|nonetype|"
                              r"indices must|not subscriptable|has no attribute|object is not", re.I)


def _norm(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", t).split())


def validar(codigo):
    """Devolve (ok, erro, meta). meta = {NOME, DESCRICAO, GATILHOS}."""
    try:
        arvore = ast.parse(codigo)
    except SyntaxError as e:
        return False, f"erro de sintaxe na linha {e.lineno}: {e.msg}", None
    meta, tem_executar = {}, False
    for no in ast.walk(arvore):
        if isinstance(no, (ast.Import, ast.ImportFrom)):
            nomes = [a.name for a in no.names] if isinstance(no, ast.Import) else [no.module or ""]
            for n in nomes:
                if n not in PERMITIDOS:
                    return False, f"import não permitido: {n}. Permitidos: {', '.join(sorted(PERMITIDOS))}", None
        elif isinstance(no, ast.Attribute) and no.attr.startswith("_"):
            return False, f"acesso a atributo interno não permitido: .{no.attr}", None
        elif isinstance(no, ast.Name) and (no.id in NOMES_PROIBIDOS or no.id.startswith("__")):
            return False, f"nome não permitido: {no.id}", None
        elif isinstance(no, (ast.Global, ast.Nonlocal)):
            return False, "global/nonlocal não permitido", None
    for no in arvore.body:
        if isinstance(no, ast.FunctionDef) and no.name == "executar":
            tem_executar = len(no.args.args) == 2
        if isinstance(no, ast.Assign) and len(no.targets) == 1 and isinstance(no.targets[0], ast.Name):
            if no.targets[0].id in ("NOME", "DESCRICAO", "GATILHOS", "EXEMPLO"):
                try:
                    meta[no.targets[0].id] = ast.literal_eval(no.value)
                except ValueError:
                    return False, f"{no.targets[0].id} precisa ser um valor fixo", None
    if not tem_executar:
        return False, "falta a função executar(pedido, james)", None
    for chave, tipo in (("NOME", str), ("DESCRICAO", str), ("GATILHOS", list)):
        if not isinstance(meta.get(chave), tipo):
            return False, f"falta {chave} ({tipo.__name__})", None
    meta["NOME"] = re.sub(r"[^a-z0-9_]", "_", _norm(meta["NOME"]).replace(" ", "_"))[:40] or "habilidade"
    if not meta["GATILHOS"]:
        return False, "GATILHOS não pode ser vazio", None
    return True, "", meta


def completar(codigo, descricao):
    """A IA às vezes esquece NOME/DESCRICAO/GATILHOS: completa a partir do pedido do dono."""
    try:
        arvore = ast.parse(codigo)
    except SyntaxError:
        return codigo
    tem = {n.targets[0].id for n in arvore.body if isinstance(n, ast.Assign) and len(n.targets) == 1
           and isinstance(n.targets[0], ast.Name)}
    extra = []
    palavras = [p for p in _norm(descricao).split() if len(p) > 3 and p not in
                ("como", "fazer", "dizer", "saber", "quero", "para", "voce", "sobre", "minha", "meus", "aprende")]
    if "NOME" not in tem:
        extra.append(f"NOME = {('_'.join(palavras[:3]) or 'habilidade')!r}")
    if "DESCRICAO" not in tem:
        extra.append(f"DESCRICAO = {descricao[:120]!r}")
    if "GATILHOS" not in tem:
        extra.append(f"GATILHOS = {[' '.join(palavras[:2])] if palavras else ['habilidade']!r}")
    return ("\n".join(extra) + "\n" + codigo) if extra else codigo


def _limites():  # roda no processo filho (Linux)
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (450 * 2**20, 450 * 2**20))
        resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
        resource.setrlimit(resource.RLIMIT_FSIZE, (2 * 2**20, 2 * 2**20))
        os.nice(5)
    except (ImportError, ValueError, OSError):
        pass


def executar_arquivo(arquivo, pedido):
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8"}
    if os.name == "nt":  # só pra testar no Windows (rede precisa de SYSTEMROOT)
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")
    try:
        p = subprocess.run([sys.executable, "-I", RUNNER, arquivo, pedido], capture_output=True, text=True,
                           timeout=TEMPO_MAX, cwd=os.path.dirname(arquivo), env=env, encoding="utf-8",
                           preexec_fn=_limites if os.name == "posix" else None)
    except subprocess.TimeoutExpired:
        return {"ok": False, "erro": f"demorou mais de {TEMPO_MAX} segundos"}
    linhas = [ln for ln in (p.stdout or "").strip().splitlines() if ln.startswith("{")]
    if not linhas:
        return {"ok": False, "erro": ((p.stderr or "").strip().splitlines() or ["sem resposta"])[-1][:300]}
    try:
        return json.loads(linhas[-1])
    except ValueError:
        return {"ok": False, "erro": "resposta inválida"}


class Habilidades:
    def __init__(self):
        os.makedirs(PASTA, exist_ok=True)
        self.lista = {}
        self.recarregar()

    def recarregar(self):
        self.lista = {}
        for arq in sorted(os.listdir(PASTA)):
            if not arq.endswith(".py"):
                continue
            caminho = os.path.join(PASTA, arq)
            with open(caminho, encoding="utf-8") as f:
                ok, erro, meta = validar(f.read())
            if ok:
                meta["arquivo"] = caminho
                self.lista[meta["NOME"]] = meta
            else:
                log.warning("habilidade %s ignorada: %s", arq, erro)
        log.info("habilidades: %s", ", ".join(self.lista) or "(nenhuma)")

    def descricoes(self):
        return [{"nome": n, "descricao": m["DESCRICAO"]} for n, m in self.lista.items()]

    def achar(self, texto):
        """Habilidade do pedido: gatilho inteiro na frase, ou palavra-chave forte dele ('clima', 'dolar')."""
        n = f" {_norm(texto)} "
        palavras = set(n.split())
        melhor, pontos = None, 0
        for nome, meta in self.lista.items():
            for g in meta["GATILHOS"]:
                g = _norm(str(g))
                if g and f" {g} " in n and 100 + len(g) > pontos:
                    melhor, pontos = nome, 100 + len(g)
            chaves = {p for g in meta["GATILHOS"] for p in _norm(str(g)).split()
                      if len(p) >= 4 and p not in PALAVRAS_FRACAS}
            comuns = len(chaves & palavras)
            if comuns and comuns > pontos:
                melhor, pontos = nome, comuns
        return melhor

    def achar_por_nome(self, nome):
        if nome in self.lista:
            return nome
        alvo = _norm(nome).replace(" ", "_")
        for n, meta in self.lista.items():
            if alvo and (alvo in n or alvo in _norm(meta["DESCRICAO"]).replace(" ", "_")):
                return n
        return None

    def usar(self, nome, pedido):
        meta = self.lista.get(nome)
        if not meta:
            return {"ok": False, "erro": "não existe"}
        t0 = time.time()
        r = executar_arquivo(meta["arquivo"], pedido)
        log.info("habilidade %s (%.1fs): %s", nome, time.time() - t0, r)
        return r

    def testar(self, codigo, pedido="teste"):
        """Roda o código num diretório temporário, sem instalar."""
        tmp = tempfile.mkdtemp(prefix="james_teste_")
        arq = os.path.join(tmp, "teste.py")
        with open(arq, "w", encoding="utf-8") as f:
            f.write(codigo)
        try:
            return executar_arquivo(arq, pedido)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def instalar(self, codigo):
        ok, erro, meta = validar(codigo)
        if not ok:
            raise ValueError(erro)
        destino = os.path.join(PASTA, meta["NOME"] + ".py")
        if os.path.exists(destino):  # guarda a versão anterior
            shutil.copy2(destino, destino + f".{int(time.time())}.bak")
        with open(destino, "w", encoding="utf-8") as f:
            f.write(codigo)
        self.recarregar()
        return meta["NOME"]

    def remover(self, nome):
        meta = self.lista.get(nome)
        if not meta:
            return False
        lixo = os.path.join(PASTA, ".removidas")
        os.makedirs(lixo, exist_ok=True)
        shutil.move(meta["arquivo"], os.path.join(lixo, f"{nome}.{int(time.time())}.py"))
        self.recarregar()
        return True

    def codigo(self, nome):
        meta = self.lista.get(nome)
        if not meta:
            return None
        with open(meta["arquivo"], encoding="utf-8") as f:
            return f.read()
