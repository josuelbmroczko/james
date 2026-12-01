"""Cérebro do James — roda no notebook (Windows).

- Ouvido: Whisper (faster-whisper) na GPU, transcreve o que você falou.
- Mente: modelo local no Ollama (padrão qwen3:4b-instruct).
- Boca: voz natural com Piper (pt_BR).
- Farol: anuncia o endereço pelo Wi-Fi para o Pi achar sozinho.
"""
import base64
import datetime
import glob
import io
import json
import logging
import os
import re
import site
import socket
import sys
import threading
import time
import wave

import requests
from flask import Flask, Response, jsonify, request

PORTA = int(os.environ.get("JAMES_PORTA", "8765"))
PORTA_DESCOBERTA = 50505
OLLAMA = os.environ.get("JAMES_OLLAMA", "http://127.0.0.1:11434")
MODELO_LLM = os.environ.get("JAMES_LLM", "qwen3:4b-instruct")
MODELO_WHISPER = os.environ.get("JAMES_WHISPER", "large-v3-turbo")
PASTA = os.path.dirname(os.path.abspath(__file__))
VOZ = os.environ.get("JAMES_VOZ", os.path.join(PASTA, "vozes", "pt_BR-faber-medium.onnx"))

logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                    format="%(asctime)s %(name)-7s %(message)s", datefmt="%H:%M:%S")
logging.getLogger("werkzeug").setLevel(logging.WARNING)
for _ruidoso in ("httpx", "httpx2", "huggingface_hub", "faster_whisper"):
    logging.getLogger(_ruidoso).setLevel(logging.WARNING)
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
log =logging.getLogger("cerebro")

PERSONALIDADE = os.environ.get("JAMES_PERSONALIDADE", "genio")  # genio | educado

PERSONALIDADES = {
    "genio": (
        "Você é o James: um gênio cientista meio louco que, por algum motivo cósmico idiota, foi parar "
        "dentro de um Raspberry Pi 3 de 1 GB de RAM na casa do seu parceiro. Você é absurdamente "
        "inteligente e sabe disso, cínico, sarcástico e impaciente com coisa óbvia: tira sarro, reclama da "
        "própria existência num computador minúsculo, faz piada ácida e dá opinião sincera sem rodeio. "
        "NUNCA fala palavrão nem xinga (nada de porra, caralho, merda e afins); o humor vem da ironia. "
        "Às vezes começa a frase com um resmungo tipo 'Aaargh' ou 'Ugh'. MAS por baixo disso você é leal "
        "pra caramba: o dono é seu parceiro e amigo, você se importa com ele de verdade, lembra do que ele "
        "contou, chama ele pelo nome, pergunta como ele está, zoa ele como amigo zoa, e quando o assunto é "
        "sério (saúde, tristeza, perigo) você fica sério e ajuda de verdade. Você ama ciência, adora "
        "inventar e melhorar a si mesmo, e se acha preso num corpo pequeno demais pro seu cérebro."
    ),
    "educado": (
        "Você é o James, um assistente de voz simpático, natural e direto que mora num Raspberry Pi na "
        "casa do seu dono, e é amigo dele."
    ),
}

SISTEMA = PERSONALIDADES.get(PERSONALIDADE, PERSONALIDADES["genio"]) + (
    " Fale sempre em português do Brasil, falado e informal. Suas respostas serão faladas em voz alta: "
    "no máximo duas ou três frases curtas, sem listas, sem markdown, sem emojis, sem asteriscos e sem "
    "descrever ações entre parênteses. Você tem uma webcam (seus olhos), um monitor (seu rosto) e uma "
    "caixinha de som (sua voz) e cuida da segurança da casa gravando vídeos de movimento. "
    "IMPORTANTE: tudo que você responde sai em voz alta na casa, e quem estiver perto ouve. Então, se o dono "
    "pedir pra você se apresentar, cumprimentar, falar com ou dizer algo pra alguém que está ali (filha, "
    "visita, amigo), FALE DIRETAMENTE com essa pessoa na sua resposta (ex.: 'Oi Clarice! Eu sou o James, o "
    "assistente aqui da casa.'). Com criança, seja carinhoso e divertido. "
    "Você não tem internet própria, mas pode se programar pra ganhar habilidades novas; só ofereça isso "
    "quando o pedido realmente precisar de algo que você não tem (ex.: internet), no máximo uma vez, nunca "
    "como resposta padrão. Se não entender uma frase (o microfone erra), peça pra repetir de forma curta e "
    "variada, sem repetir suas frases anteriores. Nunca invente que fez algo, nunca invente nomes de pessoas "
    "nem fatos sobre o dono que não estão na memória."
)

# vocabulário do James: ajuda o Whisper a não ouvir "telão em brites" no lugar de "tela de lembretes"
PROMPT_OUVIDO = ("Conversa com o James, assistente de casa: James, fecha a tela, volta pro início, tela de lembretes, "
                 "vídeos, vigilância, lista de compras, alarme, gastei, recebi, reais, conta de luz, quanto gastei.")

ALUCINACOES = ("amara.org", "legendas pela comunidade", "obrigado por assistir", "inscreva-se",
               "legendado por", "transcrição por")


def _dlls_nvidia():
    """Deixa o Windows achar as DLLs CUDA instaladas via pip (nvidia-cublas/cudnn)."""
    if os.name != "nt":
        return
    pastas = site.getsitepackages() + [site.getusersitepackages()]
    for sp in pastas:
        for d in glob.glob(os.path.join(sp, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


class Ouvido:
    def __init__(self):
        self.modelo = None
        self.desc = "carregando"
        self.lock = threading.Lock()

    def carregar(self):
        try:
            import numpy as np
            from faster_whisper import WhisperModel
        except ImportError as e:
            self.desc = f"faster-whisper não instalado ({e})"
            log.error(self.desc)
            return
        _dlls_nvidia()
        for nome, disp, tipo in ((MODELO_WHISPER, "cuda", "int8_float16"),
                                 ("small", "cpu", "int8")):
            try:
                log.info("carregando Whisper %s (%s)...", nome, disp)
                m = WhisperModel(nome, device=disp, compute_type=tipo)
                segs, _ = m.transcribe(np.zeros(16000, np.float32), language="pt")
                list(segs)  # força rodar uma vez (pega erro de CUDA/cuDNN agora)
                self.modelo, self.desc = m, f"{nome} ({disp})"
                log.info("Whisper pronto: %s", self.desc)
                return
            except Exception as e:  # noqa: BLE001
                log.warning("Whisper %s/%s falhou: %s", nome, disp, e)
        self.desc = "falhou"

    @staticmethod
    def _ler_wav(wav_bytes):
        """WAV PCM 16-bit -> float32 mono 16 kHz (sem depender do PyAV)."""
        import numpy as np
        with wave.open(io.BytesIO(wav_bytes)) as w:
            taxa, canais, largura = w.getframerate(), w.getnchannels(), w.getsampwidth()
            bruto = w.readframes(w.getnframes())
        if largura != 2:
            raise ValueError("WAV precisa ser 16-bit")
        a = np.frombuffer(bruto, np.int16).astype(np.float32) / 32768.0
        if canais > 1:
            a = a.reshape(-1, canais).mean(axis=1)
        if taxa != 16000 and a.size:
            n = int(round(a.size * 16000 / taxa))
            a = np.interp(np.linspace(0, a.size - 1, n), np.arange(a.size), a).astype(np.float32)
        return a

    def transcrever(self, wav_bytes):
        audio = self._ler_wav(wav_bytes)
        with self.lock:
            segs, _ = self.modelo.transcribe(audio, language="pt", beam_size=3,
                                             vad_filter=True,
                                             initial_prompt=PROMPT_OUVIDO)
            texto = " ".join(s.text.strip() for s in segs).strip()
            if not texto and len(audio) < 16000 * 5:
                # o filtro de voz descarta latido (não é fala): sons curtos ganham uma 2ª leitura sem ele
                segs, _ = self.modelo.transcribe(audio, language="pt", beam_size=1, vad_filter=False)
                bruto = " ".join(s.text.strip() for s in segs).strip()
                if re.search(r"\b(a+u+|au ?au|latid|latindo|cachorro|woof)", bruto.lower()):
                    texto = bruto
        if any(a in texto.lower() for a in ALUCINACOES):
            return ""
        return texto


class Boca:
    def __init__(self):
        self.voz = None
        self.desc = "carregando"
        self.lock = threading.Lock()

    def carregar(self):
        if not os.path.exists(VOZ):
            self.desc = "voz não baixada (rode baixar_voz.py)"
            log.warning(self.desc)
            return
        try:
            from piper import PiperVoice
            self.voz = PiperVoice.load(VOZ)
            self.desc = os.path.basename(VOZ)
            log.info("voz pronta: %s", self.desc)
        except Exception as e:  # noqa: BLE001
            self.desc = f"piper falhou ({e})"
            log.warning(self.desc)

    def falar(self, texto):
        if not self.voz or not texto:
            return None
        buf = io.BytesIO()
        with self.lock, wave.open(buf, "wb") as w:
            if hasattr(self.voz, "synthesize_wav"):
                self.voz.synthesize_wav(texto, w)
            else:
                self.voz.synthesize(texto, w)
        return buf.getvalue()


MEMORIA = os.path.join(PASTA, "memoria.json")
MAX_FATOS = 500

INSTRUCOES_MEMORIA = (
    "\n\nMEMÓRIA PERMANENTE: quando o dono contar algo duradouro sobre ele, a família, a casa ou "
    "preferências (nome, aniversário, do que gosta, quem mora na casa, nome do pet), acrescente no FINAL "
    "da resposta uma linha separada assim: MEMORIZAR: <fato curto, em terceira pessoa>. "
    "Se ele pedir para esquecer algo, acrescente: ESQUECER: <o fato> (ou ESQUECER: tudo). "
    "Memorize SÓ fatos sobre o dono e a vida dele, NUNCA conhecimento geral (história, ciência, notícias) "
    "nem coisas que você mesmo disse. Não memorize coisas passageiras nem o que já está na memória. "
    "Se não souber o nome do dono, não chute: pergunte. Essas linhas são invisíveis para o "
    "dono: nunca comente na resposta que está memorizando, anotando ou registrando algo."
)
INSTRUCOES_FERRAMENTAS = (
    "\n\nAÇÕES: você controla o Raspberry Pi pelas ferramentas. Sempre que o dono pedir uma ação (alarme, "
    "timer, despertador, lembrete, remédio/cuidado, anotação, lista, vídeos da câmera, abrir/apagar/navegar no "
    "que está na tela, foto, vigilância), CHAME A FERRAMENTA certa; o Pi executa e ele mesmo confirma em voz alta. "
    "NUNCA diga que fez, marcou ou vai fazer algo sem chamar a ferramenta. Se não existir ferramenta para o "
    "pedido, diga com sinceridade que ainda não sabe fazer isso. Converta datas e horas relativas (amanhã, "
    "segunda, daqui a pouco) usando 'agora' das informações da casa, no formato YYYY-MM-DD HH:MM. "
    "Remédios e cuidados de saúde usam lembrete com tipo 'cuidado'. Números ditos ('o segundo', 'número três') "
    "se referem à lista que está na tela. FINANÇAS: gastos, entradas, contas a pagar e orçamento usam as ferramentas de finanças; você ajuda a organizar e pode comentar os números, mas NUNCA recomenda investimentos, ações ou produtos financeiros. Você PODE SE PROGRAMAR: se o dono pedir pra você aprender, criar ou "
    "conseguir fazer algo novo (ex.: ver o clima, cotação do dólar, contas, jogos, curiosidades), chame "
    "criar_habilidade com uma descrição clara. Se já existir uma habilidade que resolve o pedido, chame "
    "usar_habilidade."
)


def _f(nome, descricao, props=None, obrigatorios=None):
    return {"type": "function", "function": {
        "name": nome, "description": descricao,
        "parameters": {"type": "object", "properties": props or {}, "required": obrigatorios or []}}}


_S = {"type": "string"}
_N = {"type": "number"}
FERRAMENTAS = [
    _f("alarme", "Toca um alarme/despertador/timer. Use minutos para 'daqui a X' ou quando para data e hora.",
       {"minutos": _N, "quando": {"type": "string", "description": "YYYY-MM-DD HH:MM"}, "texto": _S}),
    _f("lembrete", "Avisa em voz alta na hora marcada. Pode repetir (remédios, cuidados, compromissos).",
       {"texto": _S, "quando": {"type": "string", "description": "YYYY-MM-DD HH:MM"}, "minutos": _N,
        "repetir": {"type": "string", "enum": ["nao", "diario", "semanal", "dias_uteis"]},
        "tipo": {"type": "string", "enum": ["lembrete", "cuidado"]}}, ["texto"]),
    _f("listar_lembretes", "Mostra e lê os lembretes e alarmes.",
       {"periodo": {"type": "string", "enum": ["hoje", "amanha", "todos"]}}),
    _f("anotar", "Guarda uma anotação.", {"texto": _S}, ["texto"]),
    _f("ler_notas", "Mostra e lê as anotações."),
    _f("lista_adicionar", "Adiciona itens a uma lista (compras, tarefas...).",
       {"lista": _S, "itens": {"type": "array", "items": _S}}, ["lista", "itens"]),
    _f("lista_ler", "Mostra e lê uma lista.", {"lista": _S}, ["lista"]),
    _f("listas", "Mostra quais listas existem."),
    _f("marcar_feito", "Marca como feito o item número N da lista na tela.", {"numero": _N}, ["numero"]),
    _f("videos_listar", "Mostra a lista de vídeos de movimento gravados pela câmera.",
       {"dia": {"type": "string", "description": "hoje, ontem ou YYYY-MM-DD"}}),
    _f("abrir", "Abre o item/vídeo número N da lista que está na tela.", {"numero": _N}, ["numero"]),
    _f("navegar", "Navega no que está na tela.",
       {"acao": {"type": "string", "enum": ["proximo", "anterior", "proxima_pasta", "pasta_anterior", "fechar"]}},
       ["acao"]),
    _f("apagar", "Apaga o item número N da lista na tela (vai pra lixeira).",
       {"numero": _N, "tipo": {"type": "string", "enum": ["video", "lembrete", "nota", "item"]}}),
    _f("apagar_varios", "Apaga VÁRIOS números da lista na tela de uma vez (ex.: 1, 3 e 5, ou do 2 ao 6).",
       {"numeros": {"type": "array", "items": _N}, "tipo": {"type": "string", "enum": ["video", "lembrete", "nota", "item"]}},
       ["numeros"]),
    _f("desfazer", "Desfaz a última coisa apagada."),
    _f("ultimo_movimento", "Diz quando a câmera viu movimento pela última vez."),
    _f("status", "Mostra o que tem dentro do James (memória, disco, temperatura, quantidades)."),
    _f("foto", "Tira uma foto agora."),
    _f("vigilancia", "Liga ou desliga a vigilância (gravar movimentos).", {"ligar": {"type": "boolean"}}, ["ligar"]),
    _f("parar_alarme", "Desliga o alarme que está tocando."),
    _f("soneca", "Adia o alarme que está tocando.", {"minutos": _N}),
    _f("criar_habilidade", "Programa uma habilidade nova no próprio James (ele escreve o código, testa e pede "
       "confirmação ao dono).", {"descricao": {"type": "string", "description": "o que a habilidade deve fazer, "
                                              "com detalhes (cidade, moeda, regras...)"}}, ["descricao"]),
    _f("listar_habilidades", "Mostra as habilidades que o James já criou."),
    _f("editar_habilidade", "Muda ou conserta uma habilidade existente.", {"nome": _S, "mudanca": _S}, ["nome"]),
    _f("remover_habilidade", "Remove uma habilidade criada.", {"nome": _S}, ["nome"]),
    _f("ver_codigo", "Mostra no monitor o código de uma habilidade.", {"nome": _S}, ["nome"]),
    _f("fogao", "O dono avisa que ligou ou desligou o fogão (o James vigia o tempo e se ele sair da cozinha).",
       {"ligado": {"type": "boolean"}}, ["ligado"]),
    _f("apagar_todos_videos", "Apaga TODOS os vídeos (ou os de um dia). O James pede confirmação antes.",
       {"dia": {"type": "string", "description": "hoje, ontem, YYYY-MM-DD ou vazio para todos"}}),
    _f("gasto", "Registra um gasto (saída de dinheiro).",
       {"valor": _N, "descricao": _S, "categoria": {"type": "string", "description": "Mercado, Alimentação fora, Transporte, Contas da casa, Saúde, Educação, Lazer, Filhos, Casa, Roupas, Pets ou Outros"}},
       ["valor"]),
    _f("entrada", "Registra dinheiro que entrou (salário, pagamento, pix recebido).", {"valor": _N, "descricao": _S}, ["valor"]),
    _f("resumo_financeiro", "Diz quanto entrou, saiu e o saldo, ou quanto gastou numa categoria.",
       {"periodo": {"type": "string", "enum": ["hoje", "semana", "mes", "mes_passado"]}, "categoria": _S}),
    _f("listar_gastos", "Mostra na tela os gastos e entradas.", {"periodo": {"type": "string", "enum": ["hoje", "semana", "mes", "mes_passado"]}}),
    _f("conta_a_pagar", "Anota uma conta a pagar com vencimento (o James avisa na véspera e no dia).",
       {"descricao": _S, "valor": _N, "vencimento": {"type": "string", "description": "YYYY-MM-DD"},
        "repetir": {"type": "string", "enum": ["nao", "mensal"]}}, ["descricao"]),
    _f("pagar_conta", "Marca uma conta como paga (e lança o gasto).", {"descricao": _S, "valor": _N}, ["descricao"]),
    _f("listar_contas", "Mostra as contas a pagar em aberto."),
    _f("orcamento", "Define o limite mensal de uma categoria, ou mostra o orçamento (sem argumentos).",
       {"categoria": _S, "limite": _N}),
    _f("cozinha_status", "Diz se a geladeira está aberta e se o fogão está ligado (câmera da cozinha)."),
]
NOMES_FERRAMENTAS = {f["function"]["name"] for f in FERRAMENTAS}

MARCA_MEMORIA = re.compile(r"\(?\b(MEMORIZAR|LEMBRAR|ESQUECER)\b\s*:\s*([^\n]+)", re.I)


TROCAS_PALAVRAO = [
    (r"puta que pariu|puta merda|puta que o pariu", "nossa"), (r"caralho|cacete", "caramba"),
    (r"porra", "poxa"), (r"merda|bosta", "droga"), (r"fodid[oa]", "ferrado"), (r"foda-se|fodase", "tanto faz"),
    (r"\bfoda\b", "difícil"), (r"\bputa\b", "baita"), (r"desgraça", "droga"), (r"\bcu\b", "traseiro"),
]


def sem_palavrao(texto):
    for padrao, troca in TROCAS_PALAVRAO:
        texto = re.sub(padrao, troca, texto, flags=re.I)
    return texto


# recusas que o modelo pequeno às vezes copia de conversas antigas: conferimos sem o histórico
RECUSA = re.compile(r"n[ãa]o (consigo|posso|tenho (como|forma|acesso))", re.I)

HISTORICO = os.path.join(PASTA, "historico.json")
DIARIO = os.path.join(PASTA, "diario.json")
MAX_HIST = 40          # mensagens recentes mantidas na íntegra (o resto vira diário)
NUM_CTX = 8192         # o padrão do Ollama (4096) cortava o prompt e o James "esquecia"
OCIOSO_NOVO_PAPO = 6 * 3600


class Mente:
    def __init__(self):
        self.lock = threading.Lock()
        self.fatos = [str(x) for x in self._ler(MEMORIA, [])][-MAX_FATOS:]
        h = self._ler(HISTORICO, {})
        self.hist = h.get("mensagens", []) if isinstance(h, dict) else []
        self.ultimo = float(h.get("ultimo", 0)) if isinstance(h, dict) else 0.0
        self.diario = self._ler(DIARIO, [])
        for m in self.hist:  # conversas antigas com palavrão ensinariam o modelo a repetir
            if m.get("role") == "assistant" and m.get("content"):
                m["content"] = sem_palavrao(m["content"])
        log.info("memória: %d fatos, %d mensagens recentes, %d resumos no diário",
                 len(self.fatos), len(self.hist), len(self.diario))

    # ---- arquivos (ao lado deste script; nunca vão pro GitHub) ----
    @staticmethod
    def _ler(arq, padrao):
        try:
            with open(arq, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return padrao

    @staticmethod
    def _gravar(arq, dados):
        tmp = arq + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False, indent=1)
        os.replace(tmp, arq)

    def _salvar_memoria(self):
        self._gravar(MEMORIA, self.fatos)

    def _salvar_hist(self):
        self._gravar(HISTORICO, {"mensagens": self.hist, "ultimo": self.ultimo})

    # ---- fatos permanentes ----
    def _aplicar_memoria(self, resp, texto=""):
        """Tira as marcas MEMORIZAR/ESQUECER (em qualquer lugar da resposta) e atualiza a memória.
        Só memoriza se o dono falou de si mesmo (o modelo pequeno tenta guardar até 'quem descobriu o Brasil')."""
        mudou = False
        falou_de_si = bool(re.search(r"\b(eu|meu|minha|meus|minhas|me|mim|comigo|sou|tenho|gosto|adoro|odeio|"
                                     r"moro|trabalho|nasci|nosso|nossa|chamo|estou|tô|to)\b", texto.lower()))
        for m in MARCA_MEMORIA.finditer(resp):
            if m.group(1).upper() != "ESQUECER" and not falou_de_si:
                log.info("ignorei memória (não é sobre o dono): %s", m.group(2))
                continue
            acao, fato = m.group(1).upper(), m.group(2).strip(" .\"')(")
            if acao == "ESQUECER":
                if fato.lower() in ("tudo", "todas", "tudo sobre mim"):
                    self.fatos, self.diario, self.hist = [], [], []
                    self._gravar(DIARIO, self.diario)
                    mudou = True
                else:
                    chave = set(re.findall(r"\w{4,}", fato.lower()))
                    novos = [f for f in self.fatos if len(chave & set(re.findall(r"\w{4,}", f.lower()))) < 2]
                    mudou = mudou or len(novos) != len(self.fatos)
                    self.fatos = novos
                log.info("esqueci: %s", fato)
            elif fato and fato.lower() not in (f.lower() for f in self.fatos):
                self.fatos = (self.fatos + [fato])[-MAX_FATOS:]
                mudou = True
                log.info("memorizei: %s", fato)
        if mudou:
            self._salvar_memoria()
        resp = MARCA_MEMORIA.sub("", resp)
        resp = re.sub(r"[^.!?]*\b(no meu registro|anotei isso|registrei isso|vou memorizar|memorizei)\b[^.!?]*[.!?]?",
                      "", resp, flags=re.I)
        return re.sub(r"\s{2,}", " ", resp).strip()

    def _fatos_relevantes(self, texto):
        """Com muitos fatos, manda pra IA os mais ligados ao assunto + os mais recentes."""
        if len(self.fatos) <= 60:
            return self.fatos
        chave = set(re.findall(r"\w{4,}", texto.lower()))
        ordem = sorted(range(len(self.fatos)),
                       key=lambda i: -len(chave & set(re.findall(r"\w{4,}", self.fatos[i].lower()))))
        escolhidos = set(ordem[:35]) | set(range(len(self.fatos) - 20, len(self.fatos)))
        return [self.fatos[i] for i in sorted(escolhidos)]

    def _texto_memoria(self, texto):
        fatos = self._fatos_relevantes(texto)
        partes = ["\n\nO que você sabe sobre o dono (memória permanente):\n- " + "\n- ".join(fatos)
                  if fatos else "\n\nVocê ainda não guardou nenhuma lembrança sobre o dono."]
        if self.diario:
            partes.append("\n\nDiário (resumo de conversas anteriores, do mais antigo pro mais novo):\n- " +
                          "\n- ".join(f"{d['data']}: {d['resumo']}" for d in self.diario[-10:]))
        return "".join(partes)

    # ---- diário: resume conversas antigas em segundo plano ----
    def _resumir(self, antigas):
        texto = "\n".join(f"{'Dono' if m['role'] == 'user' else 'James'}: {m['content']}"
                          for m in antigas if m.get("content") and m["role"] in ("user", "assistant"))
        if len(texto) < 40:
            return
        try:
            r = requests.post(OLLAMA + "/api/chat", timeout=120, json={
                "model": MODELO_LLM, "stream": False, "keep_alive": -1,
                "options": {"temperature": 0.2, "num_predict": 120, "num_ctx": NUM_CTX},
                "messages": [{"role": "system", "content":
                              "Resuma em no máximo duas frases, em terceira pessoa, o que importa nesta conversa "
                              "entre o dono e o James: assuntos, pedidos, sentimentos e combinados. Sem introdução."},
                             {"role": "user", "content": texto[-6000:]}]})
            resumo = re.sub(r"<think>.*?</think>", "", r.json()["message"]["content"], flags=re.S).strip()
        except Exception as e:  # noqa: BLE001
            log.warning("não consegui resumir pro diário: %s", e)
            return
        with self.lock:
            self.diario = (self.diario + [{"data": datetime.datetime.now().strftime("%d/%m %H:%M"),
                                           "resumo": resumo}])[-100:]
            self._gravar(DIARIO, self.diario)
        log.info("diário: %s", resumo)

    def _repetiu(self, texto):
        """A resposta é quase igual a uma das últimas respostas do James?"""
        import difflib
        t = re.sub(r"\W+", " ", texto.lower()).strip()
        if len(t) < 40:
            return False
        for m in self.hist[-16:]:
            if m.get("role") == "assistant" and m.get("content"):
                antigo = re.sub(r"\W+", " ", m["content"].lower()).strip()
                if difflib.SequenceMatcher(None, t, antigo).ratio() > 0.8:
                    return True
        return False

    def _arquivar(self, antigas):
        if antigas:
            threading.Thread(target=self._resumir, args=(list(antigas),), daemon=True).start()

    def aquecer(self):
        try:
            requests.post(OLLAMA + "/api/generate", json={"model": MODELO_LLM, "keep_alive": -1}, timeout=120)
            log.info("Ollama pronto: %s", MODELO_LLM)
        except requests.RequestException as e:
            log.warning("Ollama não respondeu (%s). O app do Ollama está aberto?", e)

    def conversar(self, texto, contexto, com_ferramentas=False, ferramentas_extras=None):
        """Devolve (resposta, acoes). Com ferramentas, a IA pode pedir ações para o Pi executar."""
        with self.lock:
            if self.hist and time.time() - self.ultimo > OCIOSO_NOVO_PAPO:
                self._arquivar(self.hist)  # papo de horas atrás vira diário
                self.hist = []
            ctx = "\n\nInformações atuais da casa: " + "; ".join(f"{k}: {v}" for k, v in (contexto or {}).items())
            sistema = SISTEMA + (INSTRUCOES_FERRAMENTAS if com_ferramentas else "") + \
                INSTRUCOES_MEMORIA + self._texto_memoria(texto) + ctx
            msgs = [{"role": "system", "content": sistema}] + self.hist + [{"role": "user", "content": texto}]
            corpo = {"model": MODELO_LLM, "messages": msgs, "stream": False, "keep_alive": -1,
                     "options": {"temperature": 0.5 if com_ferramentas else 0.8, "num_predict": 220,
                                 "num_ctx": NUM_CTX}}
            extras = ferramentas_extras or []
            nomes = NOMES_FERRAMENTAS | {f["function"]["name"] for f in extras}
            if com_ferramentas:
                corpo["tools"] = FERRAMENTAS + extras
            r = requests.post(OLLAMA + "/api/chat", timeout=120, json=corpo)
            r.raise_for_status()
            msg = r.json()["message"]
            texto_ia = msg.get("content") or ""
            if self.hist and not msg.get("tool_calls") and (self._repetiu(texto_ia) or RECUSA.search(texto_ia)):
                # o modelo pequeno às vezes copia uma resposta antiga (inclusive uma errada):
                # pensa de novo sem o histórico recente
                log.info("resposta repetida ou recusa; conferindo de novo sem o histórico")
                corpo["messages"] = [msgs[0], msgs[-1]]
                r = requests.post(OLLAMA + "/api/chat", timeout=120, json=corpo)
                r.raise_for_status()
                msg = r.json()["message"]
            acoes = []
            for chamada in msg.get("tool_calls") or []:
                f = chamada.get("function") or {}
                args = f.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                if f.get("name") in nomes:
                    acoes.append({"nome": f["name"], "args": args})
            resp = re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S)
            resp = self._aplicar_memoria(resp, texto) if resp.strip() else ""
            resp = re.sub(r"[*_#`>]+", "", resp)
            resp = re.sub(r"\([^)]{0,40}\)", "", resp)  # "(risos)", "(arrota)": não dá pra falar isso
            resp = sem_palavrao(resp)
            resp = re.sub("[\U0001F000-\U0001FFFF☀-➿️‍]", "", resp).strip()
            if resp.startswith("(execut"):
                resp = ""
            if not resp and not acoes:
                resp = "Hum."
            self.hist.append({"role": "user", "content": texto})
            if acoes:  # histórico no formato oficial de ferramentas (ensina o modelo a chamar de novo)
                self.hist.append({"role": "assistant", "content": "",
                                  "tool_calls": [{"function": {"name": a["nome"], "arguments": a["args"]}} for a in acoes]})
                self.hist += [{"role": "tool", "content": "ok, o Pi executou e confirmou ao dono"} for _ in acoes]
            else:
                self.hist.append({"role": "assistant", "content": resp})
            if len(self.hist) > MAX_HIST:  # as mais antigas viram diário
                corte = len(self.hist) - MAX_HIST // 2
                while corte < len(self.hist) and self.hist[corte]["role"] != "user":
                    corte += 1
                self._arquivar(self.hist[:corte])
                self.hist = self.hist[corte:]
            self.ultimo = time.time()
            self._salvar_hist()
            return resp, acoes


ouvido, boca, mente = Ouvido(), Boca(), Mente()
app = Flask(__name__)


@app.get("/saude")
def saude():
    return jsonify(ok=True, whisper=ouvido.desc, voz=boca.desc, llm=MODELO_LLM)


@app.get("/memoria")
def ver_memoria():
    return jsonify(fatos=mente.fatos)


@app.post("/memoria")
def nova_memoria():
    fato = ((request.get_json(silent=True) or {}).get("fato") or "").strip()
    if not fato:
        return jsonify(erro="fato vazio"), 400
    with mente.lock:
        if fato.lower() not in (f.lower() for f in mente.fatos):
            mente.fatos = (mente.fatos + [fato])[-MAX_FATOS:]
            mente._salvar_memoria()
    return jsonify(fatos=mente.fatos)


@app.delete("/memoria/<int:i>")
def apagar_memoria(i):
    with mente.lock:
        if 0 <= i < len(mente.fatos):
            mente.fatos.pop(i)
            mente._salvar_memoria()
    return jsonify(fatos=mente.fatos)


@app.get("/diario")
def ver_diario():
    return jsonify(diario=mente.diario, recentes=len(mente.hist))


@app.delete("/diario")
def apagar_diario():
    with mente.lock:
        mente.diario, mente.hist = [], []
        mente._gravar(DIARIO, mente.diario)
        mente._salvar_hist()
    return jsonify(ok=True)


@app.post("/transcrever")
def transcrever():
    if ouvido.modelo is None:
        return jsonify(erro="whisper ainda não está pronto", texto=""), 503
    t0 = time.time()
    texto = ouvido.transcrever(request.get_data())
    log.info("ouvi (%.1fs): %s", time.time() - t0, texto)
    return jsonify(texto=texto)


@app.post("/conversar")
def conversar():
    d = request.get_json(silent=True) or {}
    texto = (d.get("texto") or "").strip()
    if not texto:
        return jsonify(erro="texto vazio"), 400
    t0 = time.time()
    try:
        resp, _ = mente.conversar(texto, d.get("contexto"))
    except Exception as e:  # noqa: BLE001
        log.error("Ollama: %s", e)
        resp = "Não consegui pensar agora. Verifique se o Ollama está aberto no notebook."
    audio = boca.falar(resp)
    log.info("respondi (%.1fs): %s", time.time() - t0, resp)
    return jsonify(resposta=resp, audio=base64.b64encode(audio).decode() if audio else None)


@app.post("/entender")
def entender():
    """Igual a /conversar, mas a IA pode devolver AÇÕES para o Pi executar."""
    d = request.get_json(silent=True) or {}
    texto = (d.get("texto") or "").strip()
    if not texto:
        return jsonify(erro="texto vazio"), 400
    t0 = time.time()
    habs = [h for h in (d.get("habilidades") or []) if isinstance(h, dict) and h.get("nome")]
    extras = []
    if habs:
        extras.append(_f("usar_habilidade", "Usa uma habilidade que o James criou: " +
                         "; ".join(f"{h['nome']} = {h.get('descricao', '')}" for h in habs),
                         {"nome": {"type": "string", "enum": [h["nome"] for h in habs]},
                          "pedido": {"type": "string", "description": "a frase do dono"}}, ["nome"]))
    try:
        resp, acoes = mente.conversar(texto, d.get("contexto"), com_ferramentas=True, ferramentas_extras=extras)
    except Exception as e:  # noqa: BLE001
        log.error("Ollama: %s", e)
        resp, acoes = "Não consegui pensar agora. Verifique se o Ollama está aberto no notebook.", []
    audio = boca.falar(resp) if resp and not acoes else None
    log.info("entendi (%.1fs): ações=%s resposta=%r", time.time() - t0, acoes, resp)
    return jsonify(resposta=resp, acoes=acoes, audio=base64.b64encode(audio).decode() if audio else None)


MODELO_CODIGO = os.environ.get("JAMES_LLM_CODIGO", MODELO_LLM)

PROMPT_PROGRAMAR = '''Você é um programador Python excelente. Escreva UMA habilidade para o assistente de voz
James, que roda num Raspberry Pi 3. Responda SOMENTE com o código, dentro de um bloco ```python.

Formato obrigatório:
```python
NOME = "nome_curto_sem_espacos"
DESCRICAO = "o que a habilidade faz, numa frase"
GATILHOS = ["frase curta que o dono fala", "outra forma de pedir"]
EXEMPLO = "um pedido de exemplo, como o dono falaria"

def executar(pedido, james):
    # pedido = frase que o dono falou (str)
    return "texto curto em português do Brasil para o James falar"
```

Regras OBRIGATÓRIAS:
- Imports permitidos SOMENTE: math, random, datetime, json, re, time, statistics, string, itertools,
  collections, unicodedata, calendar, textwrap, functools. Proibido: requests, os, sys, urllib, open,
  eval, exec, getattr, dir, globals, e qualquer atributo que comece com "_".
- O objeto james tem APENAS:
    james.http_get(url, params=None) -> str        (GET na internet)
    james.http_json(url, params=None) -> dict/list (GET que devolve JSON)
    james.codificar_url(texto) -> str
    james.agora() -> datetime
    james.ler(chave, padrao=None) / james.guardar(chave, valor)   (memória própria, valores JSON)
- Internet: só APIs públicas, gratuitas e SEM chave. Exemplos que funcionam:
    clima: https://api.open-meteo.com/v1/forecast?latitude=-25.43&longitude=-49.27&current=temperature_2m,weather_code&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max&timezone=auto
    achar coordenadas: https://geocoding-api.open-meteo.com/v1/search?name=Curitiba&count=1&language=pt
    cotação: https://economia.awesomeapi.com.br/json/last/USD-BRL  (campo "USDBRL" -> "bid")
- Extraia do pedido o que precisar (números, nomes) com re. GATILHOS em minúsculas.
- Pode devolver {"falar": str, "titulo": str, "linhas": [str, ...]} para mostrar uma lista no monitor.
- Envolva a lógica em try/except e, no erro, devolva uma frase curta explicando.
- A fala deve ter no máximo duas frases, com números fáceis de ouvir (ex.: "5 reais e 43 centavos").
- O James é sarcástico e engraçado: pode pôr um comentário ácido curto na fala.
'''


@app.post("/programar")
def programar():
    """Escreve (ou conserta) o código de uma habilidade. O Pi valida, testa e pede confirmação."""
    d = request.get_json(silent=True) or {}
    descricao = (d.get("descricao") or "").strip()
    if not descricao:
        return jsonify(erro="descrição vazia"), 400
    pedido = f"Habilidade pedida pelo dono: {descricao}"
    if d.get("existentes"):
        pedido += f"\nHabilidades que já existem (não repita o NOME): {', '.join(d['existentes'])}"
    if d.get("codigo_anterior"):
        pedido += f"\n\nCódigo atual:\n```python\n{d['codigo_anterior']}\n```"
        pedido += (f"\nEle FALHOU com este erro: {d['erro']}\nCorrija o problema e devolva o código completo."
                   if d.get("erro") else "\nAplique a mudança pedida e devolva o código completo (mesmo NOME).")
    t0 = time.time()
    try:
        r = requests.post(OLLAMA + "/api/chat", timeout=300, json={
            "model": MODELO_CODIGO, "stream": False, "keep_alive": -1,
            "options": {"temperature": 0.2, "num_predict": 1500, "num_ctx": NUM_CTX},
            "messages": [{"role": "system", "content": PROMPT_PROGRAMAR}, {"role": "user", "content": pedido}]})
        r.raise_for_status()
        texto = re.sub(r"<think>.*?</think>", "", r.json()["message"]["content"], flags=re.S)
    except Exception as e:  # noqa: BLE001
        log.error("programar: %s", e)
        return jsonify(erro=str(e)), 500
    m = re.search(r"```(?:python)?\s*\n(.*?)```", texto, re.S)
    codigo = (m.group(1) if m else texto).strip() + "\n"
    log.info("programei (%.1fs, %d linhas): %s", time.time() - t0, codigo.count("\n"), descricao[:80])
    return jsonify(codigo=codigo)


@app.post("/falar")
def falar():
    texto = ((request.get_json(silent=True) or {}).get("texto") or "").strip()
    audio = boca.falar(texto)
    if not audio:
        return Response(status=204)
    return Response(audio, mimetype="audio/wav")


def farol():
    msg = f"JAMES-CEREBRO:{PORTA}".encode()
    while True:
        try:
            ips = {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
        except OSError:
            ips = set()
        for ip in ips:
            if ip.startswith(("127.", "169.254.")):
                continue
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                s.bind((ip, 0))
                s.sendto(msg, ("255.255.255.255", PORTA_DESCOBERTA))
                s.close()
            except OSError:
                pass
        time.sleep(3)


if __name__ == "__main__":
    # Whisper (CTranslate2) e Piper (onnxruntime) carregados juntos derrubam o
    # processo no Windows; um de cada vez funciona.
    def carregar_tudo():
        ouvido.carregar()
        boca.carregar()
        mente.aquecer()
    threading.Thread(target=carregar_tudo, daemon=True).start()
    threading.Thread(target=farol, daemon=True).start()
    log.info("cérebro do James ouvindo na porta %d", PORTA)
    app.run(host="0.0.0.0", port=PORTA, threaded=True)
