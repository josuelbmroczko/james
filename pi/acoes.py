"""Ações que o James executa DE VERDADE no Pi. Cada ação devolve o texto que
ele fala, sempre baseado no que realmente aconteceu.

Telas: algumas ações mostram uma lista numerada (ou um vídeo) no monitor.
"abre o 3", "apaga o 2", "próximo"... valem para a última lista mostrada.
"""
import datetime
import logging
import os
import re
import shutil
import time

from dados import FMT, agora, nome_lista

log = logging.getLogger("acoes")

POR_PAGINA = 8
TEMPO_TELA = 120  # segundos que uma lista fica no monitor sem ninguém mexer
DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]


def falar_hora(dt):
    h, m = dt.hour, dt.minute
    base = "meia-noite" if h == 0 else "meio-dia" if h == 12 else ("uma" if h in (1, 13) else str(h))
    if base in ("meia-noite", "meio-dia"):
        return base if m == 0 else f"{base} e {m}"
    return f"{base} hora{'s' if base != 'uma' else ''}" if m == 0 else f"{base} e {m:d}"


def falar_quando(dt):
    hoje = agora().date()
    if dt.date() == hoje:
        dia = "hoje"
    elif dt.date() == hoje + datetime.timedelta(days=1):
        dia = "amanhã"
    elif (dt.date() - hoje).days < 7:
        dia = DIAS[dt.weekday()]
    else:
        dia = f"dia {dt.day} de {MESES[dt.month - 1]}"
    return f"{dia} às {falar_hora(dt)}"


def falavel(texto):
    """Deixa números bons de ouvir: 'R$ 5.5649' -> '5 reais e 56 centavos', '23.7°C' -> '23 graus'."""
    def reais(m):
        r, c = int(m.group(1)), int((m.group(2) or "0")[:2].ljust(2, "0"))
        return f"{r} rea{'l' if r == 1 else 'is'}" + (f" e {c} centavos" if c else "")
    texto = re.sub(r"R\$\s*(\d+)(?:[.,](\d+))?", reais, texto)
    texto = re.sub(r"(-?\d+)(?:[.,]\d+)?\s*°\s*C?", lambda m: f"{m.group(1)} graus", texto)
    texto = re.sub(r"(\d+)[.,](\d)\d+", r"\1,\2", texto)  # 3.14159 -> 3,1
    return texto


def plural(n, um, varios):
    return f"{n} {um if n == 1 else varios}"


class Acoes:
    def __init__(self, cfg, estado, dados, camera, agenda, salvar_vigilancia):
        self.cfg = cfg
        self.estado = estado
        self.dados = dados
        self.camera = camera
        self.agenda = agenda
        self.salvar_vigilancia = salvar_vigilancia
        self.ctx = None           # última lista numerada mostrada
        self.lixeira_videos = []  # [(origem, destino)] para desfazer
        self.ultimo_apagado = None  # "videos" | "dados"
        self.lixeira = os.path.join(cfg["pasta_fotos"], ".lixeira")
        # definidos em james.py
        self.habilidades = None
        self.cerebro = None
        self.falar = None         # fala na hora (pra avisar antes de tarefas demoradas)
        self.pendente = None      # habilidade programada esperando "sim"

    # ================================================================ util
    def executar(self, nome, args=None):
        args = {k: v for k, v in (args or {}).items() if v not in (None, "")}
        f = getattr(self, "a_" + nome, None)
        if not f:
            log.warning("ação desconhecida: %s %s", nome, args)
            return None
        log.info("ação: %s %s", nome, args)
        try:
            return f(**args)
        except TypeError as e:
            log.warning("argumentos errados para %s: %s (%s)", nome, args, e)
            return "Não entendi direito os detalhes desse pedido."
        except Exception as e:  # noqa: BLE001
            log.exception("erro na ação %s", nome)
            return f"Tive um erro ao fazer isso: {e}"

    def _mostrar_lista(self, titulo, linhas, fonte, ids, pagina=0, extra=None):
        self.ctx = {"titulo": titulo, "linhas": linhas, "fonte": fonte, "ids": ids,
                    "pagina": pagina, "extra": extra or {}, "quando": time.time()}
        self._atualizar_tela()

    def _atualizar_tela(self):
        c = self.ctx
        ini = c["pagina"] * POR_PAGINA
        self.estado.set(tela={"tipo": "lista", "titulo": c["titulo"], "inicio": ini,
                              "linhas": c["linhas"][ini:ini + POR_PAGINA], "total": len(c["linhas"]),
                              "paginas": max(1, -(-len(c["linhas"]) // POR_PAGINA)), "pagina": c["pagina"]},
                        tela_ate=time.time() + TEMPO_TELA)

    def _ctx_valido(self):
        return self.ctx if self.ctx and time.time() - self.ctx["quando"] < 600 else None

    @staticmethod
    def _num(numero):
        try:
            return int(numero)
        except (TypeError, ValueError):
            return None

    def _resolver_quando(self, minutos=None, hora=None, quando=None, segundos=None):
        if segundos is not None or minutos is not None:
            return agora() + datetime.timedelta(minutes=float(minutos or 0), seconds=float(segundos or 0))
        if quando:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
                try:
                    return datetime.datetime.strptime(str(quando)[:19], fmt)
                except ValueError:
                    continue
        if hora:
            h, _, m = str(hora).replace("h", ":").partition(":")
            alvo = agora().replace(hour=int(h) % 24, minute=int(m or 0), second=0)
            if alvo <= agora():
                alvo += datetime.timedelta(days=1)
            return alvo
        return None

    # ================================================================ básico
    def a_horas(self):
        return f"São {falar_hora(agora())}."

    def a_data(self):
        a = agora()
        return f"Hoje é {DIAS[a.weekday()]}-feira, {a.day} de {MESES[a.month - 1]}.".replace(
            "sábado-feira", "sábado").replace("domingo-feira", "domingo")

    def a_foto(self):
        return "Pronto, tirei uma foto." if self.camera.tirar_foto() else "Não consegui acessar a câmera."

    def a_vigilancia(self, ligar=True):
        ligar = ligar not in (False, "false", "nao", "não", 0, "0")
        self.estado.set(vigilancia=ligar)
        self.salvar_vigilancia(ligar)
        return "Vigilância ligada. Vou gravar qualquer movimento." if ligar else "Vigilância desligada."

    def a_fechar(self):
        self.estado.set(tela=None)
        return "Ok."

    # ================================================================ alarmes e lembretes
    def a_alarme(self, minutos=None, hora=None, quando=None, segundos=None, texto=None):
        q = self._resolver_quando(minutos, hora, quando, segundos)
        if not q:
            return "Pra quando é o alarme?"
        if q <= agora():
            q += datetime.timedelta(days=1)
        self.dados.criar_lembrete(texto or "alarme", q, tipo="alarme")
        falta = (q - agora()).total_seconds()
        if falta < 3600:
            m = max(1, round(falta / 60))
            return f"Alarme marcado para daqui a {plural(m, 'minuto', 'minutos')}, às {falar_hora(q)}."
        return f"Alarme marcado para {falar_quando(q)}."

    def a_lembrete(self, texto, minutos=None, hora=None, quando=None, repetir="nao", tipo="lembrete"):
        q = self._resolver_quando(minutos, hora, quando)
        if not q:
            return f"Quando eu devo te lembrar de {texto}?"
        repetir = repetir if repetir in ("nao", "diario", "semanal", "dias_uteis") else "nao"
        tipo = "cuidado" if tipo == "cuidado" else "lembrete"
        if q <= agora():  # horário que já passou: a próxima vez é amanhã (ou a próxima repetição)
            from dados import proxima_vez
            q = proxima_vez({"quando": q.strftime(FMT), "repetir": repetir if repetir != "nao" else "diario"})
        self.dados.criar_lembrete(texto, q, repetir, tipo)
        rep = {"diario": ", todos os dias", "semanal": ", toda semana", "dias_uteis": ", de segunda a sexta"}.get(repetir, "")
        return f"Combinado. Vou te lembrar de {texto} {falar_quando(q)}{rep}."

    def a_listar_lembretes(self, periodo="todos", tipo=None):
        ate = None
        if periodo == "hoje":
            ate = agora().replace(hour=23, minute=59, second=59)
        elif periodo == "amanha":
            ate = (agora() + datetime.timedelta(days=1)).replace(hour=23, minute=59, second=59)
        lems = self.dados.lembretes(ate=ate, tipo=tipo)
        if not lems:
            return "Você não tem nenhum lembrete." if periodo == "todos" else f"Nada marcado para {periodo.replace('amanha', 'amanhã')}."
        linhas = []
        for l_ in lems:
            q = datetime.datetime.strptime(l_["quando"], FMT)
            icone = {"alarme": "[alarme]", "cuidado": "[cuidado]"}.get(l_["tipo"], "-")
            rep = {"diario": " (todo dia)", "semanal": " (semanal)", "dias_uteis": " (dias úteis)"}.get(l_["repetir"], "")
            linhas.append(f"{icone} {q:%d/%m %H:%M} - {l_['texto']}{rep}")
        self._mostrar_lista("Lembretes e alarmes", linhas, "lembretes", [l_["id"] for l_ in lems])
        primeiros = "; ".join(f"{l_['texto']} {falar_quando(datetime.datetime.strptime(l_['quando'], FMT))}"
                              for l_ in lems[:3])
        return f"Você tem {plural(len(lems), 'lembrete', 'lembretes')}. {primeiros}."

    def a_parar_alarme(self):
        return "Alarme desligado." if self.agenda.parar() else "Não tem nenhum alarme tocando."

    def a_soneca(self, minutos=5):
        m = self._num(minutos) or 5
        return f"Tá bom, toco de novo daqui a {m} minutos." if self.agenda.soneca(m) else "Não tem alarme pra adiar."

    # ================================================================ notas
    def a_anotar(self, texto):
        self.dados.anotar(texto)
        return "Anotado."

    def a_ler_notas(self):
        notas = self.dados.notas()
        if not notas:
            return "Você não tem nenhuma anotação."
        self._mostrar_lista("Anotações", [n["texto"] for n in notas], "notas", [n["id"] for n in notas])
        ultimas = ". ".join(n["texto"] for n in notas[-3:])
        return f"Você tem {plural(len(notas), 'anotação', 'anotações')}. As últimas: {ultimas}."

    # ================================================================ listas
    def a_lista_adicionar(self, lista, itens):
        if isinstance(itens, str):
            itens = [i for i in itens.replace(" e ", ",").split(",")]
        itens = [i.strip() for i in itens if i and i.strip()]
        if not itens:
            return "O que eu coloco na lista?"
        nome = self.dados.adicionar_itens(lista, itens)
        return f"Coloquei {', '.join(itens)} na lista de {nome}."

    def a_lista_ler(self, lista):
        nome = nome_lista(lista)
        itens = self.dados.itens(nome)
        if not itens:
            return f"A lista de {nome} está vazia."
        linhas = [("[feito] " if i["feito"] else "") + i["texto"] for i in itens]
        self._mostrar_lista(f"Lista de {nome}", linhas, "itens", [i["id"] for i in itens], extra={"lista": nome})
        faltam = [i["texto"] for i in itens if not i["feito"]]
        return f"Na lista de {nome} tem: {', '.join(faltam) or 'tudo já marcado como feito'}."

    def a_listas(self):
        ls = self.dados.listas()
        if not ls:
            return "Você ainda não tem nenhuma lista."
        self._mostrar_lista("Suas listas", [f"{l_['lista']} ({l_['total']} itens)" for l_ in ls], "listas",
                            [l_["lista"] for l_ in ls])
        return "Suas listas: " + ", ".join(l_["lista"] for l_ in ls) + "."

    def a_marcar_feito(self, numero):
        c = self._ctx_valido()
        n = self._num(numero)
        if not c or c["fonte"] != "itens" or not n or not 1 <= n <= len(c["ids"]):
            return "Me mostra a lista primeiro e diga o número do item."
        self.dados.marcar_feito(c["ids"][n - 1])
        self.a_lista_ler(c["extra"]["lista"])
        return f"Marquei o item {n} como feito."

    # ================================================================ vídeos (eventos de movimento)
    def _dia(self, dia):
        hoje = datetime.date.today()
        if dia in (None, "", "hoje"):
            return hoje.strftime("%Y-%m-%d")
        if dia == "ontem":
            return (hoje - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        if dia == "anteontem":
            return (hoje - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
        return str(dia)[:10]

    def _videos(self, dia):
        return [i for i in self.camera.listar_dia(dia) if i["tipo"] == "movimento" and i["fotos"]]

    @staticmethod
    def _rotulo_dia(dia):
        d = datetime.datetime.strptime(dia, "%Y-%m-%d").date()
        hoje = datetime.date.today()
        if d == hoje:
            return "hoje"
        if d == hoje - datetime.timedelta(days=1):
            return "ontem"
        return f"dia {d.day} de {MESES[d.month - 1]}"

    def a_videos_listar(self, dia=None):
        dia = self._dia(dia)
        vids = self._videos(dia)
        rot = self._rotulo_dia(dia)
        if not vids:
            dias = self.camera.listar_dias()
            return f"Não tem vídeos de {rot}." + (" Diga próxima pasta para ver outro dia." if dias else "")
        linhas = [f"{v['hora']}  -  {v['duracao']:.0f} s de vídeo" for v in vids]
        self._mostrar_lista(f"Vídeos de {rot} ({dia[8:10]}/{dia[5:7]})", linhas, "videos",
                            [v["hora"] for v in vids], extra={"dia": dia})
        return (f"Tem {plural(len(vids), 'vídeo', 'vídeos')} de {rot}. O mais recente às "
                f"{vids[0]['hora'][:5].replace(':', ' e ')}. Diga abre o número tal.")

    def a_video_abrir(self, numero=1):
        c = self._ctx_valido()
        if not c or c["fonte"] != "videos":
            self.a_videos_listar()
            c = self._ctx_valido()
            if not c or c["fonte"] != "videos":
                return "Não tem vídeos pra abrir."
        n = self._num(numero) or 1
        if not 1 <= n <= len(c["ids"]):
            return f"Só tem {plural(len(c['ids']), 'vídeo', 'vídeos')} nessa lista."
        dia = c["extra"]["dia"]
        vid = next((v for v in self._videos(dia) if v["hora"] == c["ids"][n - 1]), None)
        if not vid:
            return "Esse vídeo não existe mais."
        frames = [os.path.join(self.camera.pasta, p) for p in vid["fotos"]]
        c["extra"]["aberto"] = n
        self.estado.set(tela={"tipo": "video", "titulo": f"Vídeo {n} - {self._rotulo_dia(dia)} às {vid['hora']}",
                              "frames": frames, "numero": n, "total": len(c["ids"]), "fps": vid.get("fps", 4)},
                        tela_ate=time.time() + max(TEMPO_TELA, vid.get("duracao", 10) * 3))
        return f"Abrindo o vídeo {n}."

    def a_navegar(self, acao="proximo"):
        c = self._ctx_valido()
        tela = self.estado.tela or {}
        if acao == "fechar":
            return self.a_fechar()
        if not c:
            return "Não tem nada aberto pra navegar. Peça pra eu mostrar os vídeos, lembretes ou uma lista."
        if c["fonte"] == "videos" and acao in ("proxima_pasta", "pasta_anterior"):
            dias = self.camera.listar_dias()  # mais recente primeiro
            atual = c["extra"]["dia"]
            i = dias.index(atual) if atual in dias else -1
            j = i + 1 if acao == "proxima_pasta" else i - 1
            if not 0 <= j < len(dias):
                return "Não tem mais pastas nessa direção."
            return self.a_videos_listar(dias[j])
        if tela.get("tipo") == "video" and acao in ("proximo", "anterior"):
            n = c["extra"].get("aberto", 1) + (1 if acao == "proximo" else -1)
            if not 1 <= n <= len(c["ids"]):
                return "Esse é o último vídeo." if acao == "proximo" else "Esse é o primeiro vídeo."
            return self.a_video_abrir(n)
        if acao in ("proximo", "anterior"):
            paginas = max(1, -(-len(c["linhas"]) // POR_PAGINA))
            p = c["pagina"] + (1 if acao == "proximo" else -1)
            if not 0 <= p < paginas:
                return "Não tem mais itens nessa direção."
            c["pagina"], c["quando"] = p, time.time()
            self._atualizar_tela()
            return f"Página {p + 1} de {paginas}."
        if acao == "voltar_lista" and c:
            c["quando"] = time.time()
            self._atualizar_tela()
            return "Voltei pra lista."
        return "Não entendi pra onde ir."

    def a_abrir(self, numero):
        """'abre o 3' — depende do que está na tela."""
        c = self._ctx_valido()
        if c and c["fonte"] == "listas":
            n = self._num(numero)
            if n and 1 <= n <= len(c["ids"]):
                return self.a_lista_ler(c["ids"][n - 1])
        if c and c["fonte"] in ("lembretes", "notas", "itens"):
            n = self._num(numero)
            if n and 1 <= n <= len(c["linhas"]):
                return c["linhas"][n - 1]
        return self.a_video_abrir(numero)

    def a_apagar(self, numero=None, tipo=None):
        c = self._ctx_valido()
        tela = self.estado.tela or {}
        if numero is None and tela.get("tipo") == "video" and c:
            numero = c["extra"].get("aberto")
        n = self._num(numero)
        mapa = {"video": "videos", "videos": "videos", "lembrete": "lembretes", "alarme": "lembretes",
                "nota": "notas", "anotacao": "notas", "item": "itens"}
        pedida = mapa.get((tipo or "").lower())
        if pedida and (not c or c["fonte"] != pedida):
            # pediu outro tipo do que está na tela: mostra a lista certa e pergunta (nunca apaga às cegas)
            mostrar = {"videos": self.a_videos_listar, "lembretes": self.a_listar_lembretes,
                       "notas": self.a_ler_notas}.get(pedida)
            if mostrar:
                mostrar()
                return "Mostrei a lista na tela. Qual número eu apago?"
        if not c or not n or not 1 <= n <= len(c["ids"]):
            return "Qual número eu apago? Me mostra a lista primeiro, se precisar."
        alvo = c["ids"][n - 1]
        if c["fonte"] == "videos":
            dia = c["extra"]["dia"]
            origem = os.path.join(self.camera.pasta, dia, alvo.replace(":", "-"))
            destino = os.path.join(self.lixeira, f"{dia}_{alvo.replace(':', '-')}")
            os.makedirs(self.lixeira, exist_ok=True)
            shutil.move(origem, destino)
            self.lixeira_videos.append((origem, destino))
            self.ultimo_apagado = "videos"
            self.a_videos_listar(dia)
            return f"Apaguei o vídeo {n}. Se foi engano, diga desfaz."
        if c["fonte"] in ("lembretes", "notas", "itens", "lancamentos", "contas", "orcamento"):
            self.dados.apagar(c["fonte"], [alvo])
            self.ultimo_apagado = "dados"
            nome = {"lembretes": "lembrete", "notas": "anotação", "itens": "item", "lancamentos": "lançamento",
                    "contas": "conta", "orcamento": "orçamento"}[c["fonte"]]
            self._recarregar_lista(c)
            return f"Apaguei {'a' if nome == 'anotação' else 'o'} {nome} {n}. Se foi engano, diga desfaz."
        return "Isso eu não consigo apagar."

    def _recarregar_lista(self, c):
        {"lembretes": self.a_listar_lembretes, "notas": self.a_ler_notas,
         "itens": lambda: self.a_lista_ler(c["extra"]["lista"]), "lancamentos": self.a_listar_gastos,
         "contas": self.a_listar_contas, "orcamento": self.a_orcamento}[c["fonte"]]()

    def a_apagar_varios(self, numeros, tipo=None):
        """Apaga vários números da lista na tela de uma vez ('apaga o 1, o 3 e o 5')."""
        c = self._ctx_valido()
        nums = sorted({int(n) for n in (numeros or []) if str(n).isdigit() or isinstance(n, (int, float))}, reverse=True)
        if not c or not nums:
            return "Me mostra a lista primeiro e diga os números."
        if len(nums) == 1:
            return self.a_apagar(nums[0], tipo)
        validos = [n for n in nums if 1 <= n <= len(c["ids"])]
        if not validos:
            return f"Essa lista só vai até o {len(c['ids'])}."
        if c["fonte"] == "videos":
            dia = c["extra"]["dia"]
            os.makedirs(self.lixeira, exist_ok=True)
            movidos = []
            for n in validos:  # do maior pro menor: os números de baixo não mudam
                alvo = c["ids"][n - 1]
                origem = os.path.join(self.camera.pasta, dia, alvo.replace(":", "-"))
                if os.path.isdir(origem):
                    destino = os.path.join(self.lixeira, f"{dia}_{alvo.replace(':', '-')}")
                    shutil.move(origem, destino)
                    movidos.append((origem, destino))
            if movidos:
                self.lixeira_videos.append(("grupo", movidos))
                self.ultimo_apagado = "videos"
            self.a_videos_listar(dia)
            return f"Apaguei {plural(len(movidos), 'vídeo', 'vídeos')}. Se foi engano, diga desfaz."
        if c["fonte"] in ("lembretes", "notas", "itens", "lancamentos", "contas", "orcamento"):
            self.dados.apagar(c["fonte"], [c["ids"][n - 1] for n in validos])
            self.ultimo_apagado = "dados"
            self._recarregar_lista(c)
            return f"Apaguei {len(validos)} itens. Se foi engano, diga desfaz."
        return "Isso eu não consigo apagar."

    def a_apagar_todos_videos(self, dia=None):
        """Pede confirmação antes ("sim" apaga). dia=None -> todos os dias."""
        dias = [self._dia(dia)] if dia else self.camera.listar_dias()
        total = sum(len(self._videos(d)) for d in dias)
        if not total:
            return "Não tem nenhum vídeo pra apagar."
        self.pendente = {"tipo": "apagar_videos", "dia": dia, "quando": time.time()}
        onde = f"de {self._rotulo_dia(self._dia(dia))}" if dia else "no total"
        return (f"Tem certeza? São {plural(total, 'vídeo', 'vídeos')} {onde}. Vão pra lixeira e somem de vez "
                "em 7 dias. Fala sim pra apagar.")

    def apagar_videos_agora(self, dia=None):
        dias = [self._dia(dia)] if dia else self.camera.listar_dias()
        os.makedirs(self.lixeira, exist_ok=True)
        movidos, total = [], 0
        for d in dias:
            origem = os.path.join(self.camera.pasta, d)
            if not os.path.isdir(origem):
                continue
            total += len(self._videos(d))
            destino = os.path.join(self.lixeira, f"{d}_tudo_{int(time.time())}")
            shutil.move(origem, destino)
            movidos.append((origem, destino))
        if movidos:
            self.lixeira_videos.append(("grupo", movidos))
            self.ultimo_apagado = "videos"
        self.estado.set(tela=None, eventos_hoje=0 if not dia or self._dia(dia) == self._dia(None) else self.estado.eventos_hoje)
        log.info("apagados %d vídeos (%s)", total, dia or "todos")
        return f"Apaguei {plural(total, 'vídeo', 'vídeos')}. Se foi engano, diga desfaz."

    def a_desfazer(self):
        if self.ultimo_apagado == "videos" and self.lixeira_videos:
            ultimo = self.lixeira_videos.pop()
            pares = ultimo[1] if ultimo[0] == "grupo" else [ultimo]
            for origem, destino in pares:
                if os.path.exists(origem):  # a câmera já criou a pasta do dia de novo: junta
                    for nome in os.listdir(destino):
                        shutil.move(os.path.join(destino, nome), os.path.join(origem, nome))
                    shutil.rmtree(destino, ignore_errors=True)
                else:
                    os.makedirs(os.path.dirname(origem), exist_ok=True)
                    shutil.move(destino, origem)
            self.ultimo_apagado = "videos" if self.lixeira_videos else None
            return "Pronto, recuperei os vídeos." if len(pares) > 1 or ultimo[0] == "grupo" else "Pronto, recuperei o vídeo."
        if self.dados.desfazer():
            self.ultimo_apagado = None
            return "Pronto, desfiz."
        return "Não tem nada pra desfazer."

    def esvaziar_lixeira(self, dias=7):
        """Apaga de vez o que está na lixeira há mais de X dias (chamado pela câmera/limpeza)."""
        if not os.path.isdir(self.lixeira):
            return
        limite = time.time() - dias * 86400
        for nome in os.listdir(self.lixeira):
            p = os.path.join(self.lixeira, nome)
            if os.path.getmtime(p) < limite:
                shutil.rmtree(p, ignore_errors=True)

    def a_ultimo_movimento(self):
        e = self.estado
        if not e.ultimo_movimento:
            return "Não vi nenhum movimento desde que fui ligado."
        h = datetime.datetime.fromtimestamp(e.ultimo_movimento)
        vids = self._videos(datetime.date.today().strftime("%Y-%m-%d"))
        return (f"Hoje gravei {plural(len(vids), 'vídeo', 'vídeos')} de movimento. O último foi às "
                f"{falar_hora(h)}. Quer que eu mostre a lista?")

    # ================================================================ "o que tem dentro de você"
    def a_status(self):
        r = self.dados.resumo()
        linhas = []
        try:
            with open("/proc/meminfo") as f:
                mem = {ln.split(":")[0]: int(ln.split()[1]) // 1024 for ln in f}
            linhas.append(f"Memória RAM livre: {mem['MemAvailable']} de {mem['MemTotal']} MB")
        except OSError:
            pass
        try:
            uso = shutil.disk_usage(self.camera.pasta)
            linhas.append(f"Disco de fotos: {uso.free // 2**30} GB livres de {uso.total // 2**30} GB")
        except OSError:
            pass
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                linhas.append(f"Temperatura: {int(f.read()) / 1000:.0f} °C")
        except OSError:
            pass
        dias = self.camera.listar_dias()
        vids_hoje = len(self._videos(datetime.date.today().strftime("%Y-%m-%d")))
        e = self.estado
        linhas += [
            f"Cérebro no notebook: {'conectado' if e.cerebro_online else 'desligado'}",
            f"Vigilância: {'ligada' if e.vigilancia else 'desligada'} - {vids_hoje} vídeos hoje, {len(dias)} pastas",
            f"Lembretes: {r['lembretes']}   Alarmes: {r['alarmes']}",
            f"Anotações: {r['notas']}   Listas: {r['listas']}",
            f"Ligado há {int((time.time() - e.inicio) // 3600)} h {int((time.time() - e.inicio) % 3600 // 60)} min",
        ]
        self._mostrar_lista("Dentro do James", linhas, "status", list(range(len(linhas))))
        return (f"Estou com {vids_hoje} vídeos hoje, {plural(r['lembretes'], 'lembrete', 'lembretes')}, "
                f"{plural(r['notas'], 'anotação', 'anotações')} e {plural(r['listas'], 'lista', 'listas')}. "
                "Mostrei os detalhes na tela.")

    # ================================================================ habilidades (ele se programa)
    def _avisar(self, texto):
        if self.falar:
            self.falar(texto)

    def a_criar_habilidade(self, descricao, nome=None):
        from habilidades import FALHA_DISFARCADA, completar, validar
        if not self.cerebro or not self.cerebro.online:
            return "Sem o notebook eu não consigo programar. Meu cérebro de verdade tá lá, aqui eu só tenho um giga de RAM."
        anterior = self.habilidades.codigo(nome) if nome else None
        self._avisar("Aaargh, tá bom, deixa eu me programar. Me dá uns segundos." if not anterior
                     else "Tá, deixa eu mexer nessa habilidade. Segura aí.")
        self.estado.set(modo="pensando")
        codigo, erro, meta, teste = anterior, None, None, {}
        for tentativa in range(3):
            try:
                codigo = self.cerebro.programar(descricao, codigo, erro, [h["nome"] for h in self.habilidades.descricoes()])
            except Exception as e:  # noqa: BLE001
                return f"O notebook não conseguiu programar: {e}"
            codigo = completar(codigo or "", descricao.split(". Mudança pedida")[0])
            ok, erro, meta = validar(codigo)
            if not ok:
                log.info("tentativa %d reprovada na validação: %s", tentativa + 1, erro)
                continue
            teste = self.habilidades.testar(codigo, meta.get("EXEMPLO") or meta["GATILHOS"][0])
            if teste.get("ok") and teste.get("falar") and not FALHA_DISFARCADA.search(teste["falar"]):
                break
            erro = teste.get("erro") or (
                f"o código rodou mas a resposta mostra um erro interno: '{teste['falar']}'. Confira o formato "
                "real do JSON da API (imprima mentalmente a estrutura) e corrija o acesso aos campos"
                if teste.get("falar") else "a função executar não devolveu nenhum texto pra falar")
            log.info("tentativa %d falhou no teste: %s", tentativa + 1, erro)
        else:
            return f"Que droga, tentei três vezes e não consegui fazer isso funcionar. O último erro foi: {erro}"
        self.pendente = {"codigo": codigo, "meta": meta, "quando": time.time()}
        linhas = [meta["DESCRICAO"], "Ativa com: " + ", ".join(map(str, meta["GATILHOS"][:4])),
                  "Teste: " + teste["falar"][:100], "", "diga SIM para instalar ou NÃO para jogar fora"]
        self._mostrar_lista(f"Nova habilidade: {meta['NOME']}", linhas, "habilidade_nova", list(range(len(linhas))))
        return (f"Pronto, programei. {meta['DESCRICAO']}. No teste ela respondeu: {falavel(teste['falar'][:160])}. "
                "Instalo em mim? Fala sim ou não.")

    def a_confirmar(self, sim=True):
        p = self.pendente
        if not p or time.time() - p["quando"] > 600:
            self.pendente = None
            return "Não tem nada esperando confirmação."
        self.pendente = None
        self.estado.set(tela=None)
        nao = sim in (False, "false", "nao", "não", 0)
        if p.get("tipo") == "apagar_videos":
            return "Beleza, não apaguei nada." if nao else self.apagar_videos_agora(p.get("dia"))
        if nao:
            return "Beleza, joguei fora."
        nome = self.habilidades.instalar(p["codigo"])
        g = p["meta"]["GATILHOS"][0]
        return f"Instalado. Agora eu sei fazer isso. É só falar James, {g}."

    def a_usar_habilidade(self, nome, pedido=""):
        n = self.habilidades.achar_por_nome(nome) if self.habilidades else None
        if not n:
            return f"Não tenho nenhuma habilidade chamada {nome}."
        self.estado.set(modo="pensando")
        r = self.habilidades.usar(n, pedido or nome)
        if not r.get("ok"):
            return f"A habilidade {n.replace('_', ' ')} deu pau: {r.get('erro')}. Se quiser, fala: conserta a habilidade {n.replace('_', ' ')}."
        if r.get("linhas"):
            self._mostrar_lista(r.get("titulo") or n, r["linhas"], "habilidade", list(range(len(r["linhas"]))))
        return falavel(r.get("falar") or "Feito.")

    def a_listar_habilidades(self):
        hs = self.habilidades.descricoes() if self.habilidades else []
        if not hs:
            return "Ainda não aprendi nada novo. Me pede: James, aprende a fazer tal coisa."
        self._mostrar_lista("Habilidades que eu criei", [f"{h['nome']}: {h['descricao']}" for h in hs],
                            "habilidades", [h["nome"] for h in hs])
        return f"Eu já me programei pra {plural(len(hs), 'coisa', 'coisas')}: " + ", ".join(h["descricao"] for h in hs[:5]) + "."

    def _habilidade_do_pedido(self, nome, numero):
        c = self._ctx_valido()
        if numero and c and c["fonte"] == "habilidades":
            n = self._num(numero)
            if n and 1 <= n <= len(c["ids"]):
                return c["ids"][n - 1]
        return self.habilidades.achar_por_nome(nome or "") if self.habilidades else None

    def a_remover_habilidade(self, nome=None, numero=None):
        n = self._habilidade_do_pedido(nome, numero)
        if not n or not self.habilidades.remover(n):
            return "Não achei essa habilidade."
        return f"Removi a habilidade {n.replace('_', ' ')}. Fica guardada numa pasta caso você se arrependa."

    def a_editar_habilidade(self, nome=None, mudanca="corrigir o erro", numero=None):
        n = self._habilidade_do_pedido(nome, numero)
        if not n:
            return "Não achei essa habilidade pra mexer."
        meta = self.habilidades.lista[n]
        return self.a_criar_habilidade(f"{meta['DESCRICAO']}. Mudança pedida: {mudanca}", nome=n)

    def a_ver_codigo(self, nome=None, numero=None):
        n = self._habilidade_do_pedido(nome, numero)
        cod = self.habilidades.codigo(n) if n else None
        if not cod:
            return "Não achei essa habilidade."
        linhas = [ln.replace("\t", "    ") for ln in cod.splitlines() if ln.strip()]
        self._mostrar_lista(f"Código: {n}.py", linhas, "codigo", list(range(len(linhas))))
        return f"Tá na tela, {plural(len(linhas), 'linha', 'linhas')} de puro gênio. Diz próximo pra rolar."

    # ================================================================ finanças
    @property
    def fin(self):
        from financas import Financas
        if not hasattr(self, "_fin"):
            self._fin = Financas(self.dados)
        return self._fin

    def a_gasto(self, valor, descricao="", categoria=None, forma=""):
        from financas import falar_valor
        try:
            v = float(str(valor).replace(",", "."))
        except ValueError:
            return "Quanto foi o gasto?"
        cat = self.fin.lancar(v, descricao or categoria or "gasto", "saida", categoria, forma)
        aviso = self.fin.aviso_orcamento(cat)
        return f"Anotado: {falar_valor(v)} em {cat}." + (f" {aviso}" if aviso else "")

    def a_entrada(self, valor, descricao="", categoria=None):
        from financas import falar_valor
        try:
            v = float(str(valor).replace(",", "."))
        except ValueError:
            return "Quanto entrou?"
        cat = self.fin.lancar(v, descricao or "entrada", "entrada", categoria)
        return f"Boa! Entrada de {falar_valor(v)} anotada em {cat}."

    def a_resumo_financeiro(self, periodo="mes", categoria=None):
        from financas import falar_valor, mostrar_valor
        nomes = {"hoje": "hoje", "semana": "essa semana", "mes": "esse mês", "mes_passado": "no mês passado"}
        periodo = periodo if periodo in nomes else "mes"
        if categoria:
            cat = self.fin._categoria_existente(categoria)
            itens = self.fin.lancamentos(periodo, cat, "saida")
            total = sum(i["valor"] for i in itens)
            self._mostrar_lista(f"{cat} - {nomes[periodo]}",
                                [f"{i['data'][8:10]}/{i['data'][5:7]}  {mostrar_valor(i['valor'])}  {i['descricao']}" for i in itens]
                                or ["nenhum gasto"], "lancamentos", [i["id"] for i in itens])
            return f"Com {cat} você gastou {falar_valor(total)} {nomes[periodo]}, em {plural(len(itens), 'compra', 'compras')}."
        r = self.fin.resumo(periodo)
        linhas = [f"Entradas: {mostrar_valor(r['entradas'])}", f"Saídas: {mostrar_valor(r['saidas'])}",
                  f"Saldo: {mostrar_valor(r['saldo'])}", ""] + [f"{c}: {mostrar_valor(v)}" for c, v in r["por_categoria"]]
        self._mostrar_lista(f"Finanças - {nomes[periodo]}", linhas, "resumo_fin", list(range(len(linhas))))
        if not r["quantidade"]:
            return f"Não tem nada anotado {nomes[periodo]}. Me fala quando gastar ou receber alguma coisa."
        maior = f" O que mais pesou foi {r['por_categoria'][0][0]}, com {falar_valor(r['por_categoria'][0][1])}." \
            if r["por_categoria"] else ""
        sinal = "sobrou" if r["saldo"] >= 0 else "ficou no vermelho em"
        return (f"{nomes[periodo].capitalize()} entrou {falar_valor(r['entradas'])} e saiu {falar_valor(r['saidas'])}, "
                f"então {sinal} {falar_valor(abs(r['saldo']))}.{maior}")

    def a_listar_gastos(self, periodo="mes"):
        from financas import mostrar_valor
        itens = self.fin.lancamentos(periodo if periodo in ("hoje", "semana", "mes", "mes_passado") else "mes")
        if not itens:
            return "Nenhum gasto ou entrada anotado nesse período."
        linhas = [f"{i['data'][8:10]}/{i['data'][5:7]} {'+' if i['tipo'] == 'entrada' else '-'}{mostrar_valor(i['valor'])} "
                  f"{i['categoria']}: {i['descricao']}" for i in itens]
        self._mostrar_lista("Gastos e entradas", linhas, "lancamentos", [i["id"] for i in itens])
        return f"Mostrei na tela {plural(len(itens), 'lançamento', 'lançamentos')}. Pra apagar, diga apaga o número tal."

    def a_conta_a_pagar(self, descricao, valor=0, vencimento=None, dia=None, repetir="nao"):
        from financas import falar_valor
        hoje = datetime.date.today()
        if vencimento:
            venc = str(vencimento)[:10]
        elif dia:
            d = int(dia)
            venc_d = hoje.replace(day=min(d, 28)) if d > 28 else hoje.replace(day=d)
            if venc_d < hoje:
                from financas import mais_um_mes
                venc = mais_um_mes(venc_d.strftime("%Y-%m-%d"), d)
            else:
                venc = venc_d.strftime("%Y-%m-%d")
        else:
            return f"Quando vence a conta de {descricao}?"
        try:
            v = float(str(valor or 0).replace(",", "."))
        except ValueError:
            v = 0.0
        self.fin.nova_conta(descricao, v, venc, "mensal" if repetir in ("mensal", "sim", True, "true") else "nao")
        d = datetime.datetime.strptime(venc, "%Y-%m-%d")
        rep = ", todo mês" if repetir in ("mensal", "sim", True, "true") else ""
        return (f"Conta de {descricao}{' de ' + falar_valor(v) if v else ''} anotada, vence dia {d.day}/{d.month}{rep}. "
                "Eu aviso na véspera e no dia.")

    def a_pagar_conta(self, descricao, valor=None):
        from financas import falar_valor
        conta = self.fin.achar_conta(descricao)
        if not conta:
            if valor:
                return self.a_gasto(valor, descricao)
            return f"Não achei conta de {descricao} em aberto. Quanto foi? Aí eu anoto como gasto."
        self.fin.pagar_conta(conta, valor)
        prox = " Já deixei a do mês que vem anotada." if conta["repetir"] == "mensal" else ""
        return f"Marquei a conta de {conta['descricao']} como paga, {falar_valor(valor or conta['valor'])}.{prox}"

    def a_listar_contas(self):
        from financas import falar_valor, mostrar_valor
        cs = self.fin.contas()
        if not cs:
            return "Nenhuma conta em aberto. Que milagre."
        hoje = datetime.date.today().strftime("%Y-%m-%d")
        linhas = [f"{c['vencimento'][8:10]}/{c['vencimento'][5:7]}  {mostrar_valor(c['valor'])}  {c['descricao']}"
                  f"{'  [ATRASADA]' if c['vencimento'] < hoje else ''}{'  (mensal)' if c['repetir'] == 'mensal' else ''}" for c in cs]
        self._mostrar_lista("Contas a pagar", linhas, "contas", [c["id"] for c in cs])
        total = sum(c["valor"] for c in cs)
        atrasadas = [c for c in cs if c["vencimento"] < hoje]
        extra = f" Atenção: {plural(len(atrasadas), 'está atrasada', 'estão atrasadas')}." if atrasadas else ""
        return (f"Você tem {plural(len(cs), 'conta', 'contas')} em aberto, somando {falar_valor(total)}. "
                f"A próxima é {cs[0]['descricao']}, dia {cs[0]['vencimento'][8:10]}.{extra}")

    def a_orcamento(self, categoria=None, limite=None):
        from financas import falar_valor, mostrar_valor
        if categoria and limite:
            cat = self.fin.definir_orcamento(categoria, float(str(limite).replace(",", ".")))
            return f"Orçamento de {cat}: {falar_valor(limite)} por mês. Te aviso quando chegar perto."
        os_ = self.fin.orcamentos()
        if not os_:
            return "Você ainda não tem orçamento. Fala, por exemplo: define orçamento de 800 reais pro mercado."
        linhas = [f"{o['categoria']}: {mostrar_valor(o['gasto'])} de {mostrar_valor(o['limite'])} "
                  f"({int(o['gasto'] / o['limite'] * 100) if o['limite'] else 0}%)" for o in os_]
        self._mostrar_lista("Orçamento do mês", linhas, "orcamento", [o["id"] for o in os_])
        estourados = [o["categoria"] for o in os_ if o["limite"] and o["gasto"] > o["limite"]]
        return ("Tá na tela." + (f" Estourou: {', '.join(estourados)}." if estourados else " Tudo dentro do limite por enquanto."))

    # ================================================================ cozinha
    def a_fogao(self, ligado=True):
        cz = getattr(self, "cozinha", None)
        if not cz:
            return "O vigia da cozinha não está ligado."
        ligado = ligado not in (False, "false", "nao", "não", 0, "0")
        cz.marcar_fogao(ligado)
        if ligado:
            return (f"Beleza, fogão ligado. Te aviso se passar de {int(cz.conf['fogao_max_min'])} minutos "
                    "ou se você sumir da cozinha.")
        return "Fogão desligado. Menos uma chance de você incendiar a casa."

    def a_cozinha_status(self):
        cz = getattr(self, "cozinha", None)
        if not cz:
            return "O vigia da cozinha não está ligado."
        r = cz.resumo()
        if not r["zonas"]:
            return "Eu ainda não sei onde ficam a geladeira e o fogão. Marca as áreas no Gerenciador do James, na aba Cozinha."
        return f"Geladeira {r['geladeira']}. Fogão {r['fogao']}."

    def a_mostrar(self, o_que="status"):
        return {"lembretes": self.a_listar_lembretes, "alarmes": lambda: self.a_listar_lembretes(tipo="alarme"),
                "notas": self.a_ler_notas, "anotacoes": self.a_ler_notas, "listas": self.a_listas,
                "videos": self.a_videos_listar, "status": self.a_status}.get(o_que, self.a_status)()
