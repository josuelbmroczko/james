"""Painel web do James: abra http://james.local no celular ou no computador."""
import functools
import logging
import os
import threading
import time

from flask import Flask, Response, abort, jsonify, request, send_from_directory

log = logging.getLogger("web")

PAGINA = r"""<!doctype html>
<html lang="pt-br"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>James</title>
<style>
:root{--bg:#0b0d16;--card:#151927;--line:#262c40;--tx:#e6e9f2;--mut:#8a93ab;--ac:#46a0ff;--ok:#3ce68c;--bad:#ff4d4d}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{display:flex;align-items:center;gap:12px;padding:14px 16px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:2}
header h1{font-size:20px;margin:0;flex:1}.dot{width:10px;height:10px;border-radius:50%;background:#555;display:inline-block;margin-right:5px}
.on{background:var(--ok)}.pill{font-size:12px;color:var(--mut);white-space:nowrap}
main{max-width:1000px;margin:auto;padding:16px;display:grid;gap:16px;grid-template-columns:1fr}
@media(min-width:820px){main{grid-template-columns:1.4fr 1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px}
.card h2{font-size:14px;color:var(--mut);margin:0 0 10px;font-weight:600;text-transform:uppercase;letter-spacing:.04em}
#ao-vivo{width:100%;border-radius:10px;background:#000;aspect-ratio:4/3;object-fit:cover;display:block}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
button{background:#222a3f;color:var(--tx);border:1px solid var(--line);border-radius:10px;padding:10px 14px;font:inherit;cursor:pointer}
button.pri{background:var(--ac);border-color:var(--ac);color:#fff}button:active{transform:scale(.97)}
input[type=text]{flex:1;min-width:0;background:#0f1320;color:var(--tx);border:1px solid var(--line);border-radius:10px;padding:10px 12px;font:inherit}
#chat{height:260px;overflow:auto;display:flex;flex-direction:column;gap:8px;padding:4px}
.msg{padding:8px 11px;border-radius:12px;max-width:85%;line-height:1.35}
.eu{align-self:flex-end;background:#24406b}.ele{align-self:flex-start;background:#20263a}
.status{font-size:13px;color:var(--mut);margin-top:8px}
.gal{grid-column:1/-1}select{background:#0f1320;color:var(--tx);border:1px solid var(--line);border-radius:8px;padding:6px}
.evento{margin:12px 0}.evento b{font-size:13px;color:var(--mut)}
.fotos{display:flex;gap:6px;overflow-x:auto;padding:6px 0}.fotos img{height:96px;border-radius:6px;cursor:pointer}
#zoom{position:fixed;inset:0;background:#000d;display:none;align-items:center;justify-content:center;z-index:9}
#zoom img{max-width:96vw;max-height:92vh}label{font-size:13px;color:var(--mut);display:flex;align-items:center;gap:6px}
</style></head><body>
<header><h1>James</h1>
<span class="pill"><span id="d-cer" class="dot"></span>cérebro</span>
<span class="pill"><span id="d-vig" class="dot"></span>vigilância</span></header>
<main>
<section class="card"><h2>Câmera ao vivo</h2>
<img id="ao-vivo" alt="câmera">
<div class="row"><button class="pri" onclick="foto()">📸 Tirar foto</button>
<button id="b-vig" onclick="vig()">Vigilância</button></div>
<div class="status" id="st"></div></section>
<section class="card"><h2>Conversar</h2>
<div id="chat"></div>
<div class="row"><input id="txt" type="text" placeholder="Fale com o James..." onkeydown="if(event.key==='Enter')enviar()">
<button class="pri" onclick="enviar()">Enviar</button></div>
<div class="row"><label><input type="checkbox" id="alto" checked> responder em voz alta na caixinha</label></div>
<div class="row"><input id="dizer" type="text" placeholder="Fazer o James dizer..." onkeydown="if(event.key==='Enter')dizer()">
<button onclick="dizer()">🔊 Dizer</button></div></section>
<section class="card gal"><h2>Agenda, notas e listas</h2>
<div class="row"><button id="t-lem" class="pri" onclick="aba('lem')">⏰ Lembretes</button>
<button id="t-not" onclick="aba('not')">📝 Notas</button><button id="t-lis" onclick="aba('lis')">🛒 Listas</button></div>
<div id="dados" style="margin-top:10px"></div>
<div class="row" id="f-lem"><input id="l-txt" type="text" placeholder="Lembrar de...">
<input id="l-quando" type="datetime-local" style="background:#0f1320;color:var(--tx);border:1px solid var(--line);border-radius:10px;padding:8px">
<select id="l-rep"><option value="nao">uma vez</option><option value="diario">todo dia</option><option value="dias_uteis">dias úteis</option><option value="semanal">toda semana</option></select>
<select id="l-tipo"><option value="lembrete">lembrete</option><option value="cuidado">cuidado/remédio</option><option value="alarme">alarme</option></select>
<button class="pri" onclick="novoLem()">Adicionar</button></div>
<div class="row" id="f-not" style="display:none"><input id="n-txt" type="text" placeholder="Nova anotação..." onkeydown="if(event.key==='Enter')novaNota()"><button class="pri" onclick="novaNota()">Anotar</button></div>
<div class="row" id="f-lis" style="display:none"><input id="i-lista" type="text" placeholder="lista (ex.: compras)" style="max-width:160px">
<input id="i-txt" type="text" placeholder="itens, separados por vírgula" onkeydown="if(event.key==='Enter')novoItem()"><button class="pri" onclick="novoItem()">Adicionar</button></div>
</section>
<section class="card gal"><h2>Vídeos de movimento</h2>
<select id="dia" onchange="carregarDia()"></select><div id="eventos"></div></section>
</main>
<div id="zoom" onclick="this.style.display='none'"><img></div>
<script>
const $=id=>document.getElementById(id);
let est={};
async function api(u,b){const r=await fetch(u,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{});return r.json()}
function addMsg(t,c){const d=document.createElement('div');d.className='msg '+c;d.textContent=t;$('chat').appendChild(d);$('chat').scrollTop=1e9}
async function atualizar(){try{est=await api('/api/estado');
$('d-cer').className='dot'+(est.cerebro_online?' on':'');$('d-vig').className='dot'+(est.vigilancia?' on':'');
$('b-vig').textContent=est.vigilancia?'🛡️ Desligar vigilância':'🛡️ Ligar vigilância';
let s=[];s.push(est.camera_ok?'câmera ok':'câmera desconectada');
if(est.gravando_evento)s.push('🔴 gravando movimento');
if(est.ultimo_movimento)s.push('último movimento: '+new Date(est.ultimo_movimento*1000).toLocaleTimeString('pt-BR'));
s.push(est.eventos_hoje+' eventos hoje');s.push('modo: '+est.modo);$('st').textContent=s.join(' · ')}catch(e){$('st').textContent='sem conexão com o James'}}
async function foto(){const r=await api('/api/foto',{});addMsg(r.ok?'📸 Foto tirada':'Não consegui tirar a foto','ele');carregarDias()}
async function vig(){await api('/api/vigilancia',{ligada:!est.vigilancia});atualizar()}
async function enviar(){const t=$('txt').value.trim();if(!t)return;$('txt').value='';addMsg(t,'eu');
const r=await api('/api/conversar',{texto:t,falar:$('alto').checked});addMsg(r.resposta||r.erro,'ele')}
async function dizer(){const t=$('dizer').value.trim();if(!t)return;$('dizer').value='';await api('/api/dizer',{texto:t})}
async function carregarDias(){const r=await api('/api/fotos');const sel=$('dia'),atual=sel.value;sel.innerHTML='';
r.dias.forEach(d=>{const o=document.createElement('option');o.value=d;o.textContent=d.split('-').reverse().join('/');sel.appendChild(o)});
if(atual&&r.dias.includes(atual))sel.value=atual;if(r.dias.length)carregarDia();else $('eventos').textContent='Nenhuma foto ainda.'}
async function carregarDia(){const r=await api('/api/fotos/'+$('dia').value);const box=$('eventos');box.innerHTML='';
let nv=0;r.itens.forEach(ev=>{const d=document.createElement('div');d.className='evento';
const mov=ev.tipo==='movimento';if(mov)nv++;
d.innerHTML='<b>'+(mov?'#'+nv+' · ':'')+ev.hora+' — '+(mov?Math.round(ev.duracao)+' s de vídeo':'foto manual')+'</b>';
const f=document.createElement('div');f.className='fotos';
const i=document.createElement('img');i.loading='lazy';i.src='/fotos/'+ev.fotos[0];f.appendChild(i);
i.onclick=()=>mov?tocar(ev.fotos,ev.fps):zoom('/fotos/'+ev.fotos[0]);
if(mov){const b=document.createElement('button');b.textContent='▶ Assistir';b.onclick=()=>tocar(ev.fotos,ev.fps);f.appendChild(b);
const x=document.createElement('button');x.textContent='🗑';x.title='apagar (vai pra lixeira)';
x.onclick=async()=>{if(confirm('Apagar o vídeo das '+ev.hora+'?')){await api('/api/videos/apagar',{dia:$('dia').value,hora:ev.hora});carregarDia()}};f.appendChild(x)}
d.appendChild(f);box.appendChild(d)})}
let timer=null;function zoom(src){clearInterval(timer);$('zoom').querySelector('img').src=src;$('zoom').style.display='flex'}
function tocar(fotos,fps){fps=fps||10;clearInterval(timer);const imgs=fotos.map(p=>{const i=new Image();i.src='/fotos/'+p;return i});
const el=$('zoom').querySelector('img');el.src=imgs[0].src;$('zoom').style.display='flex';let k=0,t0=performance.now();
timer=setInterval(()=>{if($('zoom').style.display==='none'){clearInterval(timer);return}
const alvo=Math.floor((performance.now()-t0)/1000*fps);
if(alvo>=imgs.length+fps){t0=performance.now();k=0}  // pausa de 1 s e repete
const j=Math.min(alvo,imgs.length-1);if(j!==k&&imgs[j].complete){k=j;el.src=imgs[j].src}},1000/(fps*2))}
let abaAt='lem';function aba(a){abaAt=a;['lem','not','lis'].forEach(x=>{$('t-'+x).className=x===a?'pri':'';$('f-'+x).style.display=x===a?'flex':'none'});carregarDados()}
function linha(txt,acoes){const d=document.createElement('div');d.className='row';d.style.alignItems='center';d.style.marginTop='4px';
const s=document.createElement('span');s.style.flex='1';s.textContent=txt;d.appendChild(s);acoes.forEach(a=>d.appendChild(a));return d}
function botao(t,f){const b=document.createElement('button');b.textContent=t;b.onclick=f;b.style.padding='6px 10px';return b}
async function del(u){await fetch(u,{method:'DELETE'});carregarDados()}
async function carregarDados(){const box=$('dados');box.innerHTML='';
if(abaAt==='lem'){const r=await api('/api/lembretes');if(!r.itens.length)box.textContent='Nenhum lembrete.';
r.itens.forEach(l=>box.appendChild(linha((l.tipo==='alarme'?'⏰ ':l.tipo==='cuidado'?'❤️ ':'• ')+l.quando.slice(8,10)+'/'+l.quando.slice(5,7)+' '+l.quando.slice(11,16)+' — '+l.texto+(l.repetir!=='nao'?' ('+l.repetir.replace('_',' ')+')':''),[botao('🗑',()=>del('/api/lembretes/'+l.id))])))}
if(abaAt==='not'){const r=await api('/api/notas');if(!r.itens.length)box.textContent='Nenhuma anotação.';
r.itens.forEach(n=>box.appendChild(linha('📝 '+n.texto,[botao('🗑',()=>del('/api/notas/'+n.id))])))}
if(abaAt==='lis'){const r=await api('/api/listas');if(!r.listas.length)box.textContent='Nenhuma lista.';
for(const l of r.listas){const t=document.createElement('b');t.textContent=l.lista;t.style.display='block';t.style.marginTop='10px';box.appendChild(t);
const it=await api('/api/listas/'+encodeURIComponent(l.lista));it.itens.forEach(i=>{const s=linha((i.feito?'✅ ':'⬜ ')+i.texto,[botao(i.feito?'desmarcar':'feito',async()=>{await api('/api/itens/'+i.id+'/feito',{feito:!i.feito});carregarDados()}),botao('🗑',()=>del('/api/itens/'+i.id))]);box.appendChild(s)})}}}
async function novoLem(){const t=$('l-txt').value.trim(),q=$('l-quando').value;if(!t||!q)return alert('Preencha o texto e a data/hora');
await api('/api/lembretes',{texto:t,quando:q.replace('T',' '),repetir:$('l-rep').value,tipo:$('l-tipo').value});$('l-txt').value='';carregarDados()}
async function novaNota(){const t=$('n-txt').value.trim();if(!t)return;await api('/api/notas',{texto:t});$('n-txt').value='';carregarDados()}
async function novoItem(){const l=$('i-lista').value.trim()||'compras',t=$('i-txt').value.trim();if(!t)return;
await api('/api/listas/'+encodeURIComponent(l),{itens:t.split(',')});$('i-txt').value='';carregarDados()}
aba('lem');
$('ao-vivo').src='/stream';atualizar();carregarDias();setInterval(atualizar,2000);setInterval(carregarDias,60000);
</script></body></html>"""


def criar_app(cfg, estado, camera, voz, comandos, dados, cozinha=None, planilha=None):
    app = Flask(__name__)
    senha = cfg.get("senha_web") or ""

    def protegido(f):
        @functools.wraps(f)
        def w(*a, **k):
            if senha:
                au = request.authorization
                if not au or au.username != "james" or au.password != senha:
                    return Response("Senha necessária", 401, {"WWW-Authenticate": 'Basic realm="James"'})
            return f(*a, **k)
        return w

    @app.get("/")
    @protegido
    def inicio():
        return PAGINA

    @app.get("/stream")
    @protegido
    def stream():
        def gerar():
            camera.entrar()
            try:
                ultimo = None
                while True:
                    with camera.cond:
                        camera.cond.wait(timeout=2)
                        j = camera.jpeg
                    if j is None or j is ultimo:
                        continue
                    ultimo = j
                    yield (b"--quadro\r\nContent-Type: image/jpeg\r\nContent-Length: "
                           + str(len(j)).encode() + b"\r\n\r\n" + j + b"\r\n")
            finally:
                camera.sair()
        return Response(gerar(), mimetype="multipart/x-mixed-replace; boundary=quadro")

    @app.get("/foto.jpg")
    @protegido
    def foto_atual():
        j = camera.jpeg_atual()
        return Response(j, mimetype="image/jpeg") if j else abort(503)

    @app.get("/api/estado")
    @protegido
    def api_estado():
        return jsonify(estado.como_dict())

    @app.post("/api/vigilancia")
    @protegido
    def api_vigilancia():
        comandos.set_vigilancia(bool((request.get_json(silent=True) or {}).get("ligada")))
        return jsonify(ok=True, vigilancia=estado.vigilancia)

    @app.post("/api/foto")
    @protegido
    def api_foto():
        return jsonify(ok=bool(camera.tirar_foto()))

    @app.post("/api/conversar")
    @protegido
    def api_conversar():
        d = request.get_json(silent=True) or {}
        texto = (d.get("texto") or "").strip()
        if not texto:
            return jsonify(erro="texto vazio"), 400
        estado.set(ouvido=texto, modo="pensando")
        try:
            resposta, audio = comandos.responder(texto, origem="painel")
        finally:
            estado.set(modo="ocioso")
        estado.set(resposta=resposta)
        if d.get("falar"):
            threading.Thread(target=voz.falar, args=(resposta, audio), daemon=True).start()
        return jsonify(resposta=resposta)

    @app.post("/api/dizer")
    @protegido
    def api_dizer():
        texto = ((request.get_json(silent=True) or {}).get("texto") or "").strip()
        if texto:
            threading.Thread(target=voz.falar, args=(texto,), daemon=True).start()
        return jsonify(ok=bool(texto))

    @app.get("/api/fotos")
    @protegido
    def api_dias():
        return jsonify(dias=camera.listar_dias())

    @app.get("/api/fotos/<dia>")
    @protegido
    def api_dia(dia):
        return jsonify(itens=camera.listar_dia(dia))

    # ---- agenda, notas e listas (a mesma base que a voz usa) ----
    @app.get("/api/lembretes")
    @protegido
    def api_lembretes():
        return jsonify(itens=dados.lembretes())

    @app.post("/api/lembretes")
    @protegido
    def api_novo_lembrete():
        d = request.get_json(silent=True) or {}
        texto, quando = (d.get("texto") or "").strip(), (d.get("quando") or "").strip()
        if not texto or len(quando) < 16:
            return jsonify(erro="texto e quando (YYYY-MM-DD HH:MM) são obrigatórios"), 400
        tipo = d.get("tipo") if d.get("tipo") in ("lembrete", "cuidado", "alarme") else "lembrete"
        rep = d.get("repetir") if d.get("repetir") in ("nao", "diario", "semanal", "dias_uteis") else "nao"
        return jsonify(id=dados.criar_lembrete(texto, quando[:16] + ":00", rep, tipo))

    @app.delete("/api/lembretes/<int:i>")
    @protegido
    def api_apagar_lembrete(i):
        dados.apagar("lembretes", [i])
        return jsonify(ok=True)

    @app.get("/api/notas")
    @protegido
    def api_notas():
        return jsonify(itens=dados.notas())

    @app.post("/api/notas")
    @protegido
    def api_nova_nota():
        texto = ((request.get_json(silent=True) or {}).get("texto") or "").strip()
        return (jsonify(id=dados.anotar(texto)) if texto else (jsonify(erro="texto vazio"), 400))

    @app.delete("/api/notas/<int:i>")
    @protegido
    def api_apagar_nota(i):
        dados.apagar("notas", [i])
        return jsonify(ok=True)

    @app.get("/api/listas")
    @protegido
    def api_listas():
        return jsonify(listas=dados.listas())

    @app.get("/api/listas/<nome>")
    @protegido
    def api_lista(nome):
        return jsonify(itens=dados.itens(nome))

    @app.post("/api/listas/<nome>")
    @protegido
    def api_lista_add(nome):
        itens = (request.get_json(silent=True) or {}).get("itens") or []
        return jsonify(lista=dados.adicionar_itens(nome, [str(i) for i in itens]))

    @app.post("/api/itens/<int:i>/feito")
    @protegido
    def api_item_feito(i):
        dados.marcar_feito(i, bool((request.get_json(silent=True) or {}).get("feito", True)))
        return jsonify(ok=True)

    @app.delete("/api/itens/<int:i>")
    @protegido
    def api_apagar_item(i):
        dados.apagar("itens", [i])
        return jsonify(ok=True)

    # ---- sistema e habilidades (usado pelo Gerenciador do PC) ----
    @app.get("/api/sistema")
    @protegido
    def api_sistema():
        info = {}
        try:
            with open("/proc/meminfo") as f:
                mem = {ln.split(":")[0]: int(ln.split()[1]) // 1024 for ln in f}
            info["ram_livre_mb"], info["ram_total_mb"] = mem["MemAvailable"], mem["MemTotal"]
        except OSError:
            pass
        try:
            import shutil as _sh
            uso = _sh.disk_usage(camera.pasta)
            info["disco_livre_gb"], info["disco_total_gb"] = round(uso.free / 2**30, 1), round(uso.total / 2**30, 1)
        except OSError:
            pass
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                info["temperatura"] = round(int(f.read()) / 1000, 1)
        except OSError:
            pass
        try:
            with open("/proc/loadavg") as f:
                info["carga"] = float(f.read().split()[0])
        except OSError:
            pass
        try:
            import subprocess as _sp
            thr = _sp.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3).stdout
            bits = int(thr.strip().split("=")[1], 16)
            info["energia"] = "freando agora" if bits & 0x5 else "teve queda desde que ligou" if bits & 0x50000 else "ok"
        except Exception:  # noqa: BLE001
            pass
        info.update(dados.resumo())
        info["habilidades"] = len(comandos.acoes.habilidades.lista) if comandos.acoes.habilidades else 0
        return jsonify(info)

    @app.get("/api/habilidades")
    @protegido
    def api_habilidades():
        h = comandos.acoes.habilidades
        if not h:
            return jsonify(itens=[])
        return jsonify(itens=[{"nome": n, "descricao": m["DESCRICAO"], "gatilhos": m["GATILHOS"]}
                              for n, m in h.lista.items()])

    @app.get("/api/habilidades/<nome>")
    @protegido
    def api_habilidade_codigo(nome):
        cod = comandos.acoes.habilidades.codigo(nome) if comandos.acoes.habilidades else None
        return jsonify(codigo=cod) if cod else (jsonify(erro="não existe"), 404)

    @app.delete("/api/habilidades/<nome>")
    @protegido
    def api_habilidade_remover(nome):
        ok = comandos.acoes.habilidades.remover(nome) if comandos.acoes.habilidades else False
        return jsonify(ok=ok)

    @app.post("/api/habilidades/<nome>/usar")
    @protegido
    def api_habilidade_usar(nome):
        r = comandos.acoes.a_usar_habilidade(nome, (request.get_json(silent=True) or {}).get("pedido", ""))
        return jsonify(resposta=r)

    # ---- cozinha ----
    @app.get("/api/cozinha")
    @protegido
    def api_cozinha():
        return jsonify(cozinha.resumo() if cozinha else {})

    @app.post("/api/cozinha/zonas")
    @protegido
    def api_cozinha_zonas():
        cozinha.definir_zonas((request.get_json(silent=True) or {}).get("zonas"))
        return jsonify(cozinha.resumo())

    @app.post("/api/cozinha/calibrar")
    @protegido
    def api_cozinha_calibrar():
        zona = (request.get_json(silent=True) or {}).get("zona")
        return jsonify(ok=cozinha.calibrar(zona), cozinha=cozinha.resumo())

    @app.post("/api/cozinha/config")
    @protegido
    def api_cozinha_config():
        d = request.get_json(silent=True) or {}
        for k in ("geladeira_min", "fogao_max_min", "sem_ninguem_min", "repetir_min", "geladeira_limiar", "fogao_limiar"):
            if k in d:
                try:
                    cozinha.conf[k] = max(0.0, float(d[k]))
                except (TypeError, ValueError):
                    pass
        for k in ("ativo", "latido_ativo"):
            if k in d:
                cozinha.conf[k] = bool(d[k])
        cozinha.salvar()
        return jsonify(cozinha.resumo())

    @app.post("/api/cozinha/fogao")
    @protegido
    def api_cozinha_fogao():
        v = (request.get_json(silent=True) or {}).get("ligado")
        cozinha.marcar_fogao(None if v is None else bool(v))
        return jsonify(cozinha.resumo())

    @app.post("/api/sons/latido")
    @protegido
    def api_som_latido():
        f = request.files.get("arquivo")
        if not f or not f.filename:
            return jsonify(erro="mande um arquivo"), 400
        ext = f.filename.rsplit(".", 1)[-1].lower()
        if ext not in ("wav", "mp3"):
            return jsonify(erro="use .wav ou .mp3"), 400
        dados_som = f.read(6 * 2**20 + 1)
        if len(dados_som) > 6 * 2**20:
            return jsonify(erro="arquivo maior que 6 MB"), 400
        from cozinha import PASTA_SONS
        for velho in ("latido.wav", "latido.mp3"):
            try:
                os.remove(os.path.join(PASTA_SONS, velho))
            except OSError:
                pass
        with open(os.path.join(PASTA_SONS, f"latido.{ext}"), "wb") as out:
            out.write(dados_som)
        return jsonify(ok=True, som=f"latido.{ext}")

    @app.delete("/api/sons/latido")
    @protegido
    def api_som_latido_apagar():
        from cozinha import PASTA_SONS
        for velho in ("latido.wav", "latido.mp3"):
            try:
                os.remove(os.path.join(PASTA_SONS, velho))
            except OSError:
                pass
        return jsonify(ok=True)

    @app.post("/api/sons/latido/testar")
    @protegido
    def api_som_latido_testar():
        threading.Thread(target=cozinha.latido, kwargs={"forcar": True}, daemon=True).start()
        return jsonify(ok=True)

    # ---- planilha (Google Sheets) ----
    @app.get("/api/planilha")
    @protegido
    def api_planilha():
        return jsonify(planilha.resumo() if planilha else {})

    @app.post("/api/planilha")
    @protegido
    def api_planilha_config():
        d = request.get_json(silent=True) or {}
        planilha.configurar(d.get("url"), d.get("token"))
        return jsonify(planilha.resumo())

    @app.post("/api/planilha/sincronizar")
    @protegido
    def api_planilha_sincronizar():
        try:
            recebidas, enviadas = planilha.sincronizar()
            planilha.status.update(ultima=time.time(), erro=None)
            return jsonify(ok=True, recebidas=recebidas, enviadas=enviadas)
        except Exception as e:  # noqa: BLE001
            planilha.status["erro"] = str(e)[:200]
            return jsonify(ok=False, erro=str(e)[:200]), 502

    # ---- alarme tocando (pra parar pelo PC) ----
    @app.post("/api/alarme/parar")
    @protegido
    def api_alarme_parar():
        return jsonify(ok=comandos.acoes.agenda.parar())

    @app.post("/api/alarme/soneca")
    @protegido
    def api_alarme_soneca():
        m = (request.get_json(silent=True) or {}).get("minutos", 5)
        return jsonify(ok=comandos.acoes.agenda.soneca(int(m)))

    @app.post("/api/videos/apagar_todos")
    @protegido
    def api_videos_apagar_todos():
        d = request.get_json(silent=True) or {}
        return jsonify(resposta=comandos.acoes.apagar_videos_agora(d.get("dia")))

    # ---- finanças ----
    def _fin():
        from financas import Financas
        return Financas(dados)

    @app.get("/api/financas")
    @protegido
    def api_financas():
        f = _fin()
        periodo = request.args.get("periodo", "mes")
        r = f.resumo(periodo)
        return jsonify(resumo=r, lancamentos=f.lancamentos(periodo), contas=f.contas(so_abertas=False)[-60:],
                       orcamento=f.orcamentos())

    @app.post("/api/financas/lancamento")
    @protegido
    def api_fin_lancamento():
        d = request.get_json(silent=True) or {}
        try:
            valor = float(str(d.get("valor")).replace(",", "."))
        except (TypeError, ValueError):
            return jsonify(erro="valor inválido"), 400
        cat = _fin().lancar(valor, d.get("descricao") or "", d.get("tipo") or "saida", d.get("categoria") or None,
                            d.get("forma") or "")
        return jsonify(ok=True, categoria=cat, aviso=_fin().aviso_orcamento(cat))

    @app.post("/api/financas/conta")
    @protegido
    def api_fin_conta():
        d = request.get_json(silent=True) or {}
        if not d.get("descricao") or not d.get("vencimento"):
            return jsonify(erro="conta e vencimento são obrigatórios"), 400
        _fin().nova_conta(d["descricao"], float(str(d.get("valor") or 0).replace(",", ".")), d["vencimento"][:10],
                          "mensal" if d.get("repetir") == "mensal" else "nao")
        return jsonify(ok=True)

    @app.post("/api/financas/conta/<int:i>/pagar")
    @protegido
    def api_fin_pagar(i):
        f = _fin()
        conta = next((c for c in f.contas() if c["id"] == i), None)
        if not conta:
            return jsonify(erro="conta não encontrada ou já paga"), 404
        f.pagar_conta(conta)
        return jsonify(ok=True)

    @app.post("/api/financas/orcamento")
    @protegido
    def api_fin_orcamento():
        d = request.get_json(silent=True) or {}
        try:
            return jsonify(ok=True, categoria=_fin().definir_orcamento(d["categoria"], float(str(d["limite"]).replace(",", "."))))
        except (KeyError, TypeError, ValueError):
            return jsonify(erro="categoria e limite são obrigatórios"), 400

    @app.delete("/api/financas/<tabela>/<int:i>")
    @protegido
    def api_fin_apagar(tabela, i):
        if tabela not in ("lancamentos", "contas", "orcamento"):
            return jsonify(erro="tabela inválida"), 400
        dados.apagar(tabela, [i])
        return jsonify(ok=True)

    @app.get("/api/conversas")
    @protegido
    def api_conversas():
        from conversas import ultimas
        n = min(1000, int(request.args.get("n", 200)))
        return jsonify(itens=ultimas(n, so_james=request.args.get("so_james") == "1"))

    @app.get("/api/logs")
    @protegido
    def api_logs():
        try:
            import subprocess as _sp
            out = _sp.run(["journalctl", "-u", "james", "-n", "150", "--no-pager", "-o", "cat"],
                          capture_output=True, text=True, timeout=5).stdout
        except Exception as e:  # noqa: BLE001
            out = f"(sem acesso aos logs: {e})"
        return jsonify(linhas=[ln for ln in out.splitlines() if ln.strip()][-150:])

    @app.post("/api/videos/apagar")
    @protegido
    def api_apagar_video():
        d = request.get_json(silent=True) or {}
        dia, hora = os.path.basename(d.get("dia") or ""), (d.get("hora") or "").replace(":", "-")
        origem = os.path.join(camera.pasta, dia, os.path.basename(hora))
        if not dia or not hora or not os.path.isdir(origem):
            return jsonify(erro="vídeo não encontrado"), 404
        lixeira = os.path.join(camera.pasta, ".lixeira")
        os.makedirs(lixeira, exist_ok=True)
        destino = os.path.join(lixeira, f"{dia}_{os.path.basename(hora)}")
        import shutil
        shutil.move(origem, destino)
        comandos.acoes.lixeira_videos.append((origem, destino))
        comandos.acoes.ultimo_apagado = "videos"
        return jsonify(ok=True)

    @app.get("/fotos/<path:caminho>")
    @protegido
    def fotos(caminho):
        return send_from_directory(os.path.abspath(camera.pasta), caminho, max_age=86400)

    return app
