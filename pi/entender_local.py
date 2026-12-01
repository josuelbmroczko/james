"""Entende pedidos comuns direto no Pi (instantâneo e funciona sem notebook).
É conservador: só responde quando tem certeza. O resto vai pra IA do notebook.
Devolve uma lista de (ação, argumentos) ou None."""
import re
import unicodedata

NUMEROS = {
    "zero": 0, "um": 1, "uma": 1, "primeiro": 1, "primeira": 1, "dois": 2, "duas": 2, "segundo": 2,
    "segunda": 2, "tres": 3, "terceiro": 3, "terceira": 3, "quatro": 4, "quarto": 4, "cinco": 5,
    "quinto": 5, "seis": 6, "sexto": 6, "sete": 7, "setimo": 7, "oito": 8, "oitavo": 8, "nove": 9,
    "nono": 9, "dez": 10, "decimo": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14,
    "catorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19,
    "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60,
}
NUM = r"(\d+|(?:%s)(?: e (?:%s))?)" % ("|".join(NUMEROS), "|".join(NUMEROS))


def norm(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"(\d+)\s*[:h]\s*(\d{2})", r"\1:\2", t)
    t = re.sub(r"[^a-z0-9: ]", " ", t)
    return " ".join(t.split())


def numero(s):
    if s is None:
        return None
    s = s.strip()
    if s.isdigit():
        return int(s)
    total = 0
    for p in s.split(" e "):
        if p.strip() not in NUMEROS:
            return None
        total += NUMEROS[p.strip()]
    return total


def _tempo_relativo(n):
    """'daqui a 10 minutos', 'em meia hora', 'daqui 1 hora e meia' -> {'minutos': x}"""
    if re.search(r"\b(daqui|em|de)\s+(a\s+)?meia hora\b", n):
        return {"minutos": 30}
    m = re.search(r"\b(?:daqui|em|de|por|pra|para)\s+(?:a\s+|uns\s+|umas\s+)?" + NUM +
                  r"\s+(segundos?|minutos?|min|horas?)(\s+e\s+meia)?\b", n)
    if not m:
        return None
    v = numero(m.group(1))
    if v is None:
        return None
    u = m.group(2)
    if u.startswith("seg"):
        return {"segundos": v}
    mins = v * 60 if u.startswith("hora") else v
    if m.group(3):
        mins += 30 if u.startswith("hora") else 0.5
    return {"minutos": mins}


def _hora(n):
    """'as 7', 'as 7:30', 'as 7 e meia', 'as 19 horas' -> 'HH:MM'"""
    m = re.search(r"\b(?:as|a|para as|pras)\s+(\d{1,2})(?::(\d{2}))?(?:\s+e\s+(meia|\d{1,2}|" +
                  "|".join(NUMEROS) + r"))?(?:\s+horas?)?(?:\s+da\s+(manha|tarde|noite))?\b", n)
    if not m:
        return None
    h = int(m.group(1))
    mi = int(m.group(2)) if m.group(2) else 0
    if m.group(3):
        mi = 30 if m.group(3) == "meia" else (numero(m.group(3)) or 0)
    if m.group(4) in ("tarde", "noite") and h < 12:
        h += 12
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


def interpretar(texto, tela=None, alarme_tocando=False, pendente=False):
    n = norm(texto)
    if not n:
        return None
    s = f" {n} "
    tipo_tela = (tela or {}).get("tipo")

    # --- confirmação de habilidade nova ---
    if pendente:
        if re.match(r"^(sim|pode|instala|manda ver|bora|claro|isso|ok|beleza|pode instalar|instala ai|com certeza|vai)\b", n):
            return [("confirmar", {"sim": True})]
        if re.match(r"^(nao|cancela|deixa|esquece|joga fora|nem|negativo)\b", n):
            return [("confirmar", {"sim": False})]

    # --- cozinha ---
    if re.search(r"\b(liguei|acendi|ascendi|vou ligar|to ligando|estou ligando) o fogao\b|\b(to|estou) cozinhando\b", n):
        return [("fogao", {"ligado": True})]
    if re.search(r"\b(desliguei|apaguei|ja desliguei|ja apaguei) o fogao\b|\bfogao (ta |esta )?desligado\b", n):
        return [("fogao", {"ligado": False})]
    if re.search(r"\b(o fogao (ta|esta) (ligado|aceso)|esqueci o fogao|a geladeira (ta|esta) aberta|"
                 r"como (ta|esta) a cozinha)\b", n):
        return [("cozinha_status", {})]

    # --- finanças ---
    r = _financas(texto, n, s)
    if r:
        return r

    # --- habilidades: ele se programa ---
    m = re.search(r"\b(?:aprende|aprenda|aprender) (?:a |como )?(.{6,})$|"
                  r"\b(?:cria|crie|criar|faz|faca|programa|programe) (?:uma |um )?(?:nova )?(?:habilidade|funcao|funcionalidade|comando)"
                  r" (?:que |pra |para |de )?(.{6,})$|"
                  r"\b(?:se programa|programa voce mesmo|programe voce mesmo) (?:pra |para )?(.{6,})$|"
                  r"\bquero que voce (?:aprenda|saiba|consiga) (?:a )?(.{6,})$", n)
    if m:
        trecho = next(g for g in m.groups() if g)
        return [("criar_habilidade", {"descricao": _original(texto, trecho)})]
    m = re.search(r"\b(?:conserta|conserte|melhora|melhore|muda|mude|altera|altere|edita|edite|arruma|arrume)"
                  r" a habilidade (?:de |do |da )?(?:numero )?(\S+(?: \S+)?)(?:\s+(?:pra|para|que|e)\s+(.+))?$", n)
    if m:
        alvo = m.group(1)
        num = numero(alvo)
        return [("editar_habilidade", {"nome": None if num else alvo, "numero": num,
                                        "mudanca": _original(texto, m.group(2)) if m.group(2) else "corrigir o erro"})]
    m = re.search(r"\b(?:remove|remova|apaga|apague|deleta|delete|esquece|desinstala) a habilidade (?:de |do |da )?(?:numero )?(.+)$", n)
    if m:
        num = numero(m.group(1))
        return [("remover_habilidade", {"nome": None if num else m.group(1), "numero": num})]
    if re.search(r"\b(quais (sao )?(as )?(suas )?habilidades|o que voce (ja )?aprendeu|suas habilidades|"
                 r"mostra (as )?habilidades)\b", n):
        return [("listar_habilidades", {})]
    m = re.search(r"\b(?:mostra|mostre|ver|abre) o codigo (?:da habilidade )?(?:de |do |da )?(?:numero )?(.+)$", n)
    if m:
        num = numero(m.group(1))
        return [("ver_codigo", {"nome": None if num else m.group(1), "numero": num})]

    # --- alarme tocando: qualquer "para" desliga, "soneca" adia ---
    if alarme_tocando:
        m = re.search(r"\bmais\s+" + NUM + r"\s+minutos?\b", n)
        if "soneca" in s or m:
            return [("soneca", {"minutos": numero(m.group(1)) if m else 5})]
        if re.search(r"\b(para|pare|parar|desliga|desligar|chega|ok|acordei|cala|silencio|tudo bem|beleza)\b", n):
            return [("parar_alarme", {})]
    if re.fullmatch(r"(para|pare|desliga)( o| esse)?( alarme| despertador)?", n):
        return [("parar_alarme", {})]

    # --- navegação na tela ---
    if re.search(r"\b(volta|voltar|vai|ir) (pro|pra|para o|para a|ao|a) (inicio|comeco|rosto|tela inicial|normal)\b|"
                 r"\b(fecha|fechar|feche|sai|sair|tira) (essa|esta|a|da|dessa|desta) tela\b|\btela inicial\b|"
                 r"\b(fecha|fechar|feche) (os|as|o|a) (lembretes|videos|notas|anotacoes|lista|listas)\b", n):
        return [("navegar", {"acao": "fechar"})]
    if re.fullmatch(r"(fecha|fechar|sai|sair|pode fechar|volta pro rosto|tira da tela|esconde)( isso| a tela| a lista| o video)?", n):
        return [("navegar", {"acao": "fechar"})]
    if re.search(r"\b(proxima pasta|proximo dia|pasta seguinte|dia anterior a esse)\b", n):
        return [("navegar", {"acao": "proxima_pasta"})]
    if re.search(r"\b(pasta anterior|volta (uma |a )?pasta|dia seguinte)\b", n):
        return [("navegar", {"acao": "pasta_anterior"})]
    if re.fullmatch(r"(o |a )?(proximo|proxima|seguinte|avanca|passa)( video| pagina| item)?", n):
        return [("navegar", {"acao": "proximo"})]
    if re.fullmatch(r"(o |a )?(anterior|volta|voltar|volta um)( video| pagina| item)?", n):
        return [("navegar", {"acao": "anterior"})]
    if re.search(r"\b(volta|voltar) (pra|para|a) lista\b", n):
        return [("navegar", {"acao": "voltar_lista"})]

    # --- desfazer ---
    if re.search(r"\b(desfaz|desfazer|desfaca|recupera|volta o que (voce )?apagou)\b", n):
        return [("desfazer", {})]

    # --- apagar TODOS os vídeos (pede confirmação) ---
    if re.search(r"\b(apaga|apague|apagar|deleta|exclui|limpa|limpe|remove)\b.*\b(todos|todas|tudo)\b.*\b(videos?|gravacoes|filmagens)\b|"
                 r"\b(limpa|limpe) (os |as )?(videos|gravacoes)\b", n):
        dia = "ontem" if " ontem" in s else "hoje" if " hoje" in s else None
        return [("apagar_todos_videos", {"dia": dia})]

    # --- apagar VÁRIOS: "apaga o 1, o 3 e o 5" / "apaga do 2 ao 6" ---
    m = re.search(r"\b(?:apaga|apague|apagar|deleta|deletar|exclui|excluir|remove|remover)\b(.*)$", n)
    if m and not re.search(r"\b(as|das|hora|horas|minutos?|dia|reais|habilidade)\b", m.group(1)):
        resto = m.group(1)
        tipo = (re.search(r"\b(video|lembrete|nota|anotacao|item)", resto) or [None])[0]
        faixa = re.search(r"\b(?:do|de|dos)\s+" + NUM + r"\s+(?:ao|a|ate)\s+(?:o\s+)?" + NUM + r"\b", resto)
        if faixa and numero(faixa.group(1)) and numero(faixa.group(2)):
            a, b = sorted((numero(faixa.group(1)), numero(faixa.group(2))))
            if b - a < 60:
                return [("apagar_varios", {"numeros": list(range(a, b + 1)), "tipo": tipo})]
        nums = [numero(x) for x in re.findall(NUM, resto)]
        nums = [x for x in nums if x]
        if len(nums) >= 2:
            return [("apagar_varios", {"numeros": sorted(set(nums)), "tipo": tipo})]

    # --- apagar número N (da tela atual) ---
    m = re.search(r"\b(apaga|apague|apagar|deleta|deletar|exclui|excluir|remove|remover|tira)\s+(?:o |a )?"
                  r"(video|lembrete|alarme|nota|anotacao|item)?\s*(?:de )?(?:numero |n )?" + NUM + r"\b", n)
    if m and numero(m.group(3)):
        return [("apagar", {"numero": numero(m.group(3)), "tipo": m.group(2)})]
    if re.search(r"\b(apaga|apague|deleta|exclui)\s+(esse|este)( video)?\b", n) and tipo_tela == "video":
        return [("apagar", {})]

    # --- marcar item como feito ---
    m = re.search(r"\b(marca|marcar|risca|riscar|ja comprei|feito)\s+(?:o |a )?(?:item |numero )?" + NUM + r"\b", n)
    if m and numero(m.group(2)):
        return [("marcar_feito", {"numero": numero(m.group(2))})]

    # --- abrir número N ---
    m = re.search(r"\b(abre|abra|abrir|mostra|mostre|toca|toque|tocar|ver|passa|quero ver|coloca)\s+"
                  r"(?:o |a )?(?:video |item |nota |lista |pasta )?(?:numero |n )?" + NUM + r"\b", n)
    if m and numero(m.group(2)) and not re.search(r"\b(minutos?|horas?|segundos?)\b", n):
        return [("abrir", {"numero": numero(m.group(2))})]

    # --- horas, data ---
    if re.search(r"\b(que horas|horas sao|que hora e|hora e essa)\b", n):
        return [("horas", {})]
    if re.search(r"\b(que dia e hoje|que dia e|data de hoje|dia e hoje|que data)\b", n):
        return [("data", {})]

    # --- câmera ---
    if re.search(r"\b(tira|tire|tirar|bate|bata|faz|faca)\b.*\bfotos?\b", n):
        return [("foto", {})]
    if re.search(r"\b(para|pare) de (gravar|filmar|vigiar)\b", n):
        return [("vigilancia", {"ligar": False})]
    if re.search(r"\b(comeca|comece|volta|volte) a (gravar|filmar|vigiar)\b", n):
        return [("vigilancia", {"ligar": True})]
    if re.search(r"\b(vigilancia|seguranca|alarme da casa|monitoramento|camera|gravacao)\b", n) and \
            not re.search(r"\b(video|videos|gravacoes)\b", n):
        if re.search(r"\b(desliga|desativa|desligar|desativar|desligue|desative)\b", n):
            return [("vigilancia", {"ligar": False})]
        if re.search(r"\b(liga|ativa|ligar|ativar|ligue|ative)\b", n):
            return [("vigilancia", {"ligar": True})]

    # --- vídeos de movimento ---
    if re.search(r"\b(teve|houve|tem) (algum )?movimento\b|\balguem (passou|entrou|apareceu)\b|\bviu alguem\b", n):
        return [("ultimo_movimento", {})]
    if re.search(r"\b(videos|gravacoes|movimentos|eventos|filmagens)\b", n) and \
            re.search(r"\b(mostra|mostre|lista|listar|quais|ver|abre|abrir|exibe|tem|quero)\b", n):
        dia = "ontem" if "anteontem" not in s and " ontem" in s else "anteontem" if "anteontem" in s else "hoje"
        return [("videos_listar", {"dia": dia})]

    # --- alarme / timer ---
    if re.search(r"\b(alarme|despertador|desperta|despertar|me acorda|me acordar|timer|temporizador|cronometro|me chama)\b", n):
        rel = _tempo_relativo(n)
        if rel:
            return [("alarme", rel)]
        h = _hora(n)
        if h and not re.search(r"\b(amanha|segunda|terca|quarta|quinta|sexta|sabado|domingo|todo|toda)\b", n):
            return [("alarme", {"hora": h})]
    if re.search(r"\b(meus|quais|mostra|lista)\b.*\balarmes\b", n):
        return [("listar_lembretes", {"tipo": "alarme"})]

    # --- lembrete simples: "me lembra de X daqui 10 minutos / às 15h" ---
    m = re.search(r"\bme (?:lembra|lembre|avisa|avise) (?:de |que |pra |para )?(.+?)\s+"
                  r"((?:daqui|em)\s+.+|as\s+\d.+)$", n)
    if m and not re.search(r"\b(amanha|todo|toda|segunda|terca|quarta|quinta|sexta|sabado|domingo)\b", n):
        rel, h = _tempo_relativo(" " + m.group(2)), _hora(m.group(2))
        if rel or h:
            texto = _original(texto, m.group(1))
            return [("lembrete", dict(texto=texto, **(rel or {"hora": h})))]
    if re.search(r"\b(meus lembretes|quais (sao )?(os |meus )?lembretes|mostra (os |meus )?lembretes|"
                 r"minha agenda|agenda de (hoje|amanha)|o que (eu )?tenho (pra|para) (hoje|amanha)|"
                 r"(tem |tenho )?(alguma |algum )?(tarefa|tarefas|compromisso|compromissos)( (pra|para) (hoje|amanha))?|"
                 r"minhas tarefas|meus compromissos)\b", n) and not re.search(r"\b(adiciona|coloca|cria|anota)\b", n):
        periodo = "amanha" if "amanha" in s else "hoje" if " hoje" in s else "todos"
        return [("listar_lembretes", {"periodo": periodo})]

    # --- anotações ---
    m = re.match(r"^(?:anota|anote|anotar|toma nota|tome nota)\b(?:\s+(?:ai|isso|que|pra mim|por favor))*[\s:,]+(.{3,})$", n)
    if m:
        return [("anotar", {"texto": _original(texto, m.group(1))})]
    if re.search(r"\b(minhas notas|minhas anotacoes|(le|ler|mostra|quais) (as |minhas )?(notas|anotacoes))\b", n):
        return [("ler_notas", {})]

    # --- listas ---
    m = re.search(r"\b(?:adiciona|adicione|coloca|coloque|bota|bote|poe|ponha|inclui|inclua|acrescenta)\s+(.+?)\s+"
                  r"na lista (?:de |do |da )?(.+)$", n)
    if m:
        itens = re.split(r",| e ", _original(texto, m.group(1)))
        return [("lista_adicionar", {"lista": m.group(2), "itens": [i.strip() for i in itens if i.strip()]})]
    m = re.search(r"\b(?:o que tem|que tem|le|ler|leia|mostra|mostre|abre)\s+(?:na |a )?lista (?:de |do |da )?(.+)$", n)
    if m:
        return [("lista_ler", {"lista": m.group(1)})]
    if re.search(r"\b(minhas listas|quais listas|que listas)\b", n):
        return [("listas", {})]

    # --- o que tem dentro de você ---
    if re.search(r"\b(o que (tem|voce tem) (dentro|guardado)|seu status|seus dados|como voce esta por dentro|"
                 r"mostra (tudo|o sistema|seu sistema)|status do sistema)\b", n):
        return [("status", {})]
    return None


def _periodo(s):
    if " hoje" in s:
        return "hoje"
    if "semana" in s:
        return "semana"
    if "mes passado" in s:
        return "mes_passado"
    return "mes"


def _descricao(texto, n, verbo):
    """'gastei 45,90 no mercado' -> 'mercado' (sem o verbo, o valor e as preposições)."""
    d = re.sub(r"(?:r\$\s*)?\d+(?:[.,]\d+)*\s*(?:mil\b)?\s*(?:reais|real|conto|contos|pila)?(?:\s+e\s+\d+\s+centavos)?", " ", n)
    d = re.sub(r"\b(" + verbo + r"|r|eu|hoje|agora|ontem|ja|so|uns|umas|com|no|na|nos|nas|em|de|do|da|dos|das|pra|para|o|a|os|as|um|uma)\b", " ", d)
    d = " ".join(d.split())
    return _original(texto, d) if d else ""


def _financas(texto, n, s):
    from financas import valor_de
    valor = valor_de(texto)

    # pagar conta: "paguei a luz", "paguei a conta de água de 98 reais"
    m = re.search(r"\bpaguei (?:a |o )?(?:conta (?:de |da |do )?)?(.+)$", n)
    if m and not re.search(r"\b(no|na|em) (mercado|ifood|uber|farmacia|restaurante)\b", n):
        alvo = re.sub(r"(?:r\$\s*)?\d.*$", "", m.group(1)).replace(" de ", " ").strip()
        if alvo and (not valor or re.search(r"\b(luz|agua|internet|aluguel|condominio|gas|telefone|celular|cartao|boleto|conta|iptu|escola|plano)\b", n)):
            return [("pagar_conta", {"descricao": _original(texto, alvo), "valor": valor})]

    if valor and re.search(r"\b(gastei|paguei|comprei|torrei|saiu|foi|custou)\b", n):
        return [("gasto", {"valor": valor, "descricao": _descricao(texto, n, "gastei|paguei|comprei|torrei|saiu|foi|custou")})]
    if valor and re.search(r"\b(recebi|ganhei|entrou|caiu|me pagaram|pagaram)\b", n):
        return [("entrada", {"valor": valor, "descricao": _descricao(texto, n, "recebi|ganhei|entrou|caiu|me pagaram|pagaram")})]

    # conta a pagar: "conta de luz de 150 que vence dia 10 (todo mês)"
    m = re.search(r"\bconta (?:de |da |do )?(.+?)(?:\s+de\s+(?:r\$\s*)?\d[\d.,]*\s*(?:reais)?)?\s+(?:que\s+)?(?:vence|vencendo|com vencimento)\s+(?:no\s+|todo\s+)?dia\s+(\d{1,2})", n)
    if m and re.search(r"\b(adiciona|anota|cria|coloca|registra|tenho|nova|lembra)\b", n):
        return [("conta_a_pagar", {"descricao": _original(texto, m.group(1)), "valor": valor or 0, "dia": int(m.group(2)),
                                   "repetir": "mensal" if re.search(r"\b(todo mes|mensal|todos os meses|todo dia \d)", n) else "nao"})]

    # orçamento: "define orçamento de 800 pro mercado"
    m = re.search(r"\b(?:orcamento|limite)\s+(?:de\s+)?(?:r\$\s*)?[\d.,]+\s*(?:mil\s*)?(?:reais)?\s+(?:pro|pra|para|no|na|em|com|de)\s+(.+)$", n)
    if m and valor:
        return [("orcamento", {"categoria": m.group(1), "limite": valor})]
    if re.search(r"\b(meu orcamento|como (esta|ta) (o |meu )?orcamento|mostra (o )?orcamento)\b", n):
        return [("orcamento", {})]

    # consultas
    m = re.search(r"\bquanto (?:eu )?(?:ja )?gastei(?: .*?(?:com|no|na|de|em) (.+?))?(?: (?:hoje|essa semana|esse mes|este mes|no mes passado|mes passado))?$", n)
    if m:
        cat = m.group(1)
        if cat and re.fullmatch(r"(hoje|essa semana|esse mes|este mes|mes passado)", cat):
            cat = None
        return [("resumo_financeiro", {"periodo": _periodo(s), "categoria": cat})]
    if re.search(r"\b(meu saldo|qual (e )?o saldo|quanto (me )?sobrou|como (estao|tao|anda|andam|vao) (as |minhas )?financas|"
                 r"resumo financeiro|minhas financas|quanto (eu )?(ja )?recebi)\b", n):
        return [("resumo_financeiro", {"periodo": _periodo(s)})]
    if re.search(r"\b(quais (sao )?(as |minhas )?contas|minhas contas|contas a pagar|contas (pra|para) pagar|"
                 r"o que (eu )?tenho (pra|para|que) pagar|tem conta (pra|para) pagar|contas atrasadas)\b", n):
        return [("listar_contas", {})]
    if re.search(r"\b(mostra|lista|quais) (os |meus )?(gastos|lancamentos|despesas)\b", n):
        return [("listar_gastos", {"periodo": _periodo(s)})]
    return None


def _original(texto, trecho_norm):
    """Recupera o trecho com acentos/maiúsculas do texto original."""
    palavras = texto.split()
    alvo = trecho_norm.split()
    normais = [norm(p) for p in palavras]
    for i in range(len(palavras)):
        j, k = i, 0
        while j < len(palavras) and k < len(alvo):
            if not normais[j]:
                j += 1
                continue
            if normais[j] != alvo[k] and not normais[j].startswith(alvo[k]):
                break
            j, k = j + 1, k + 1
        if k == len(alvo):
            return " ".join(palavras[i:j]).strip(" ,.!?")
    return trecho_norm
