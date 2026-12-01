"""Gerenciador do James — app do PC (atalho na área de trabalho).

Abre uma janela (Edge em modo app) com tudo do James: câmera, vídeos, agenda,
habilidades, memória, conversa e o cérebro do notebook (liga/desliga).
Roda um servidorzinho local em 127.0.0.1:8770 que repassa os pedidos pro Pi e
pro cérebro (assim a janela não esbarra em bloqueio de navegador)."""
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

import requests
from flask import Flask, Response, jsonify, request, send_from_directory

PASTA = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(PASTA)
PASTA_CEREBRO = os.path.join(RAIZ, "cerebro")
PY_CEREBRO = os.path.join(PASTA_CEREBRO, ".venv", "Scripts", "python.exe")
LOG_CEREBRO = os.path.join(PASTA_CEREBRO, "cerebro.log")
CONFIG = os.path.join(PASTA, "gerenciador.json")
PORTA = 8770
CEREBRO = "http://127.0.0.1:8765"
OLLAMA = "http://127.0.0.1:11434"
SEM_JANELA = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW

logging.basicConfig(filename=os.path.join(PASTA, "gerenciador.log"), level=logging.INFO,
                    format="%(asctime)s %(message)s", datefmt="%d/%m %H:%M:%S")
log = logging.getLogger("gerenciador")
app = Flask(__name__, static_folder=None)
sessao = requests.Session()
estado = {"proc": None}


# ---------------------------------------------------------------- configuração
def ler_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"pi": "james.local", "ligar_cerebro": True}


def salvar_config(c):
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(c, f, indent=2)


cfg = ler_config()


def url_pi():
    return f"http://{cfg.get('pi', 'james.local')}"


_procurando = threading.Lock()
MAC_RASPBERRY = ("b8-27-eb", "dc-a6-32", "e4-5f-01", "d8-3a-dd", "28-cd-c1", "2c-cf-67")


def _eh_james(host, espera=2.0):
    try:
        r = requests.get(f"http://{host}/api/estado", timeout=espera)
        return r.ok and "vigilancia" in r.text
    except requests.RequestException:
        return False


def _candidatos():
    """IPs prováveis: o salvo, james.local, aparelhos Raspberry Pi na tabela ARP, e a rede inteira."""
    yield cfg.get("pi")
    yield "james.local"
    try:
        arp = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=5, creationflags=SEM_JANELA).stdout
        for linha in arp.splitlines():
            partes = linha.split()
            if len(partes) >= 2 and partes[1].lower().startswith(MAC_RASPBERRY):
                yield partes[0]
    except (OSError, subprocess.SubprocessError):
        pass


def achar_pi():
    """Acha o Pi mesmo que o IP mude (o Windows nem sempre resolve james.local)."""
    if not _procurando.acquire(blocking=False):
        return False
    try:
        for host in _candidatos():
            if host and _eh_james(host):
                return _guardar_pi(host)
        # último recurso: testa a rede local inteira (rápido, em paralelo)
        from concurrent.futures import ThreadPoolExecutor
        redes = set()
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")):
                redes.add(ip.rsplit(".", 1)[0])
        ips = [f"{r}.{i}" for r in redes for i in range(1, 255)]
        with ThreadPoolExecutor(64) as ex:
            for ip, ok in zip(ips, ex.map(lambda h: _eh_james(h, 0.7), ips)):
                if ok:
                    return _guardar_pi(ip)
        log.info("Pi não encontrado na rede")
        return False
    finally:
        _procurando.release()


def _guardar_pi(host):
    try:
        ip = host if host.replace(".", "").isdigit() else socket.gethostbyname(host)
    except OSError:
        ip = host
    if ip != cfg.get("pi"):
        cfg["pi"] = ip
        salvar_config(cfg)
        log.info("Pi encontrado em %s", ip)
    return True


# ---------------------------------------------------------------- cérebro (notebook)
def cerebro_online():
    try:
        return sessao.get(CEREBRO + "/saude", timeout=1.5).json()
    except (requests.RequestException, ValueError):
        return None


def ligar_cerebro():
    if cerebro_online():
        return "já estava ligado"
    if not os.path.exists(PY_CEREBRO):
        return "cérebro não instalado (rode cerebro\\instalar_cerebro.bat)"
    try:  # o Ollama precisa estar de pé
        sessao.get(OLLAMA + "/api/tags", timeout=2)
    except requests.RequestException:
        ollama = shutil.which("ollama") or os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
        if os.path.exists(ollama):
            subprocess.Popen([ollama, "serve"], creationflags=SEM_JANELA,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(3)
    saida = open(LOG_CEREBRO, "a", encoding="utf-8", errors="replace")
    estado["proc"] = subprocess.Popen([PY_CEREBRO, "cerebro.py"], cwd=PASTA_CEREBRO, creationflags=SEM_JANELA,
                                      stdout=saida, stderr=subprocess.STDOUT,
                                      env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
    log.info("cérebro ligado (pid %s)", estado["proc"].pid)
    return "ligando"


def pid_na_porta(porta):
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              f"(Get-NetTCPConnection -LocalPort {porta} -State Listen -ErrorAction SilentlyContinue)"
                              ".OwningProcess | Select-Object -First 1"],
                             capture_output=True, text=True, timeout=10, creationflags=SEM_JANELA).stdout.strip()
        return int(out) if out.isdigit() else None
    except (OSError, subprocess.SubprocessError):
        return None


def desligar_cerebro():
    p = estado["proc"]
    if p and p.poll() is None:
        p.terminate()
        estado["proc"] = None
        return "desligado"
    pid = pid_na_porta(8765)
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=SEM_JANELA)
        return "desligado"
    return "já estava desligado"


# ---------------------------------------------------------------- avisos no PC
LINK_PLANILHA = "https://docs.google.com/spreadsheets/d/1bAk_p4-g0iCtd3ihSiuS3-sxetoti7JzXK0EkE52-OE/edit"
SOM_ALARME = r"C:\Windows\Media\Alarm01.wav"
SOM_AVISO = r"C:\Windows\Media\Windows Notify Calendar.wav"


def notificar(titulo, texto):
    """Notificação do Windows (canto da tela), sem instalar nada."""
    script = (
        "$x=[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime]"
        "::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$t=$x.GetElementsByTagName('text');"
        "$t.Item(0).AppendChild($x.CreateTextNode($env:JAMES_T))>$null;"
        "$t.Item(1).AppendChild($x.CreateTextNode($env:JAMES_M))>$null;"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')"
        ".Show([Windows.UI.Notifications.ToastNotification]::new($x))")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
                         env={**os.environ, "JAMES_T": titulo, "JAMES_M": texto}, creationflags=SEM_JANELA)
    except OSError as e:
        log.warning("notificação: %s", e)


def tocar(som, repetir=False):
    try:
        import winsound
        if som is None:
            winsound.PlaySound(None, 0)
        elif os.path.exists(som):
            flags = winsound.SND_FILENAME | winsound.SND_ASYNC | (winsound.SND_LOOP if repetir else 0)
            winsound.PlaySound(som, flags)
    except (ImportError, RuntimeError) as e:
        log.warning("som: %s", e)


def vigiar_alarmes():
    """Quando o James toca um alarme ou avisa um lembrete no Pi, o PC também avisa."""
    alarme_antes, aviso_antes = "", ""
    while True:
        time.sleep(2)
        if not cfg.get("avisos_no_pc", True):
            continue
        try:
            e = sessao.get(url_pi() + "/api/estado", timeout=3).json()
        except (requests.RequestException, ValueError):
            continue
        alarme, aviso = e.get("alarme") or "", e.get("aviso") or ""
        if alarme and not alarme_antes:
            log.info("alarme no PC: %s", alarme)
            notificar("⏰ James — alarme", alarme)
            tocar(SOM_ALARME, repetir=True)
        elif alarme_antes and not alarme:
            tocar(None)
        if aviso and aviso != aviso_antes:
            log.info("aviso no PC: %s", aviso)
            notificar("James", aviso)
            if not alarme:
                tocar(SOM_AVISO)
        alarme_antes, aviso_antes = alarme, aviso


def token_planilha():
    if not cfg.get("planilha_token"):
        import secrets
        cfg["planilha_token"] = secrets.token_urlsafe(18)
        salvar_config(cfg)
    return cfg["planilha_token"]


# ---------------------------------------------------------------- rotas do gerenciador
@app.get("/")
def inicio():
    return send_from_directory(PASTA, "index.html")


@app.get("/g/estado")
def g_estado():
    pi = None
    try:
        pi = sessao.get(url_pi() + "/api/estado", timeout=2).json()
    except (requests.RequestException, ValueError):
        threading.Thread(target=achar_pi, daemon=True).start()
    try:
        ollama = sessao.get(OLLAMA + "/api/tags", timeout=1.5).ok
    except requests.RequestException:
        ollama = False
    return jsonify(pi=pi, pi_endereco=cfg.get("pi"), cerebro=cerebro_online(), ollama=ollama,
                   cerebro_nosso=bool(estado["proc"] and estado["proc"].poll() is None))


@app.post("/g/cerebro/<acao>")
def g_cerebro(acao):
    if acao == "ligar":
        return jsonify(msg=ligar_cerebro())
    if acao == "desligar":
        return jsonify(msg=desligar_cerebro())
    return jsonify(erro="ação inválida"), 400


@app.get("/g/cerebro/log")
def g_cerebro_log():
    try:
        with open(LOG_CEREBRO, encoding="utf-8", errors="replace") as f:
            linhas = f.readlines()[-150:]
    except OSError:
        linhas = ["(o cérebro ainda não foi ligado pelo gerenciador)"]
    return jsonify(linhas=[ln.rstrip() for ln in linhas])


@app.route("/g/config", methods=["GET", "POST"])
def g_config():
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        if d.get("pi"):
            cfg["pi"] = str(d["pi"]).strip().replace("http://", "").strip("/")
        if "ligar_cerebro" in d:
            cfg["ligar_cerebro"] = bool(d["ligar_cerebro"])
        salvar_config(cfg)
    return jsonify(cfg)


@app.get("/g/planilha")
def g_planilha():
    try:
        st = sessao.get(url_pi() + "/api/planilha", timeout=3).json()
    except (requests.RequestException, ValueError):
        st = {}
    return jsonify(link=LINK_PLANILHA, token=token_planilha(), url=cfg.get("planilha_url", ""), pi=st,
                   avisos_no_pc=cfg.get("avisos_no_pc", True))


@app.post("/g/planilha")
def g_planilha_salvar():
    d = request.get_json(silent=True) or {}
    if "url" in d:
        cfg["planilha_url"] = str(d["url"]).strip()
    if "avisos_no_pc" in d:
        cfg["avisos_no_pc"] = bool(d["avisos_no_pc"])
    salvar_config(cfg)
    try:
        r = sessao.post(url_pi() + "/api/planilha", json={"url": cfg.get("planilha_url", ""),
                                                          "token": token_planilha()}, timeout=5).json()
    except (requests.RequestException, ValueError) as e:
        return jsonify(erro=f"não consegui falar com o Pi: {e}"), 502
    return jsonify(ok=True, pi=r)


@app.get("/g/planilha/script")
def g_planilha_script():
    with open(os.path.join(RAIZ, "planilha", "Codigo.gs"), encoding="utf-8") as f:
        codigo = f.read().replace("COLE_O_TOKEN_AQUI", token_planilha())
    return Response(codigo, content_type="text/plain; charset=utf-8")


@app.post("/g/sair")
def g_sair():
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return jsonify(ok=True)


# ---------------------------------------------------------------- repasse pro Pi e pro cérebro
def _repassar(base, caminho):
    url = f"{base}/{caminho}"
    try:
        r = sessao.request(request.method, url, params=request.args, data=request.get_data(),
                           headers={"Content-Type": request.headers.get("Content-Type", "application/json")},
                           stream=True, timeout=(4, 300))
    except requests.RequestException as e:
        return jsonify(erro=f"sem conexão: {e.__class__.__name__}"), 502
    tipo = r.headers.get("Content-Type", "application/octet-stream")
    if tipo.startswith("multipart/x-mixed-replace"):  # vídeo ao vivo
        return Response(r.iter_content(chunk_size=8192), status=r.status_code, content_type=tipo)
    cab = {"Cache-Control": r.headers["Cache-Control"]} if "Cache-Control" in r.headers else {}
    return Response(r.content, status=r.status_code, content_type=tipo, headers=cab)


@app.route("/pi/<path:caminho>", methods=["GET", "POST", "DELETE", "PUT"])
def pi(caminho):
    return _repassar(url_pi(), caminho)


@app.route("/cerebro/<path:caminho>", methods=["GET", "POST", "DELETE"])
def cerebro(caminho):
    return _repassar(CEREBRO, caminho)


# ---------------------------------------------------------------- janela
def abrir_janela():
    url = f"http://127.0.0.1:{PORTA}"
    for edge in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(edge):
            subprocess.Popen([edge, f"--app={url}", "--window-size=1320,860",
                              f"--user-data-dir={os.path.join(PASTA, '.janela')}"], creationflags=SEM_JANELA)
            return
    webbrowser.open(url)


def ja_rodando():
    try:
        return sessao.get(f"http://127.0.0.1:{PORTA}/g/config", timeout=1).ok
    except requests.RequestException:
        return False


if __name__ == "__main__":
    if ja_rodando():  # segundo clique no atalho: só abre a janela
        abrir_janela()
        sys.exit(0)
    log.info("gerenciador iniciando")
    threading.Thread(target=achar_pi, daemon=True).start()
    threading.Thread(target=vigiar_alarmes, daemon=True).start()
    if cfg.get("ligar_cerebro", True) and "--sem-cerebro" not in sys.argv:
        threading.Thread(target=ligar_cerebro, daemon=True).start()
    if "--sem-janela" not in sys.argv:
        threading.Timer(1.0, abrir_janela).start()
    app.run(host="127.0.0.1", port=PORTA, threaded=True)
