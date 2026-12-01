"""Finanças do James: gastos, entradas, contas a pagar e orçamento por categoria.
Tudo fica no SQLite do Pi (tabelas lancamentos, contas, orcamento) e sincroniza
com o Google Sheets igual às listas. O James organiza e avisa; não dá conselho
de investimento."""
import calendar
import datetime
import logging
import re
import unicodedata

from dados import FMT, agora

log = logging.getLogger("financas")

# palavra na descrição -> categoria (a primeira que bater ganha)
CATEGORIAS = [
    ("Mercado", "mercado supermercado feira hortifruti padaria acougue atacadao assai carrefour compras do mes"),
    ("Alimentação fora", "ifood restaurante lanche lanchonete pizza hamburguer delivery almoco jantar cafe bar sorvete"),
    ("Transporte", "uber 99 taxi onibus metro gasolina combustivel posto estacionamento pedagio passagem"),
    ("Contas da casa", "luz energia agua internet aluguel condominio gas telefone celular conta iptu"),
    ("Saúde", "farmacia remedio medico consulta exame dentista plano de saude hospital academia"),
    ("Educação", "escola faculdade curso livro material escolar mensalidade"),
    ("Lazer", "cinema netflix spotify streaming viagem show jogo passeio presente"),
    ("Filhos", "clarice crianca fralda brinquedo creche"),
    ("Casa", "movel moveis loja ferramenta limpeza utensilio eletrodomestico reforma"),
    ("Roupas", "roupa sapato tenis camisa calca loja de roupa"),
    ("Pets", "racao veterinario pet"),
    ("Salário", "salario pagamento freela freelance servico trabalho"),
]
ENTRADA_PALAVRAS = ("recebi", "ganhei", "entrou", "caiu", "salario", "me pagaram", "pagaram")


def _n(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def categorizar(descricao, tipo="saida"):
    d = f" {_n(descricao)} "
    for cat, palavras in CATEGORIAS:
        for p in palavras.split():
            if f" {p} " in d or (len(p) > 5 and p in d):
                if cat == "Salário" and tipo != "entrada":
                    continue
                return cat
    return "Outras entradas" if tipo == "entrada" else "Outros"


def valor_de(texto):
    """Acha o valor em reais numa frase: '45,90', 'R$ 1.500', '3 mil', '45 reais e 90 centavos', '1.250,50'."""
    t = _n(texto)
    m = re.search(r"(\d+)\s*(?:reais|real|conto|contos)\s+e\s+(\d{1,2})\s*centavos", t)
    if m:
        return int(m.group(1)) + int(m.group(2)) / 100
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*mil\b", t)
    if m:
        return float(m.group(1).replace(",", ".")) * 1000
    m = re.search(r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)(?=\s*(?:reais|real|conto|contos|pila|r\$|\b|$))", t)
    if not m:
        return None
    n = m.group(1)
    if "." in n and "," in n:          # 1.250,50
        n = n.replace(".", "").replace(",", ".")
    elif "," in n:                     # 45,90
        n = n.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+", n):  # 1.500 (milhar)
        n = n.replace(".", "")
    try:
        return float(n)
    except ValueError:
        return None


def falar_valor(v):
    v = round(float(v or 0), 2)
    reais, cent = int(v), int(round((v - int(v)) * 100))
    if reais == 0 and cent:
        return f"{cent} centavos"
    txt = f"{reais} rea{'l' if reais == 1 else 'is'}"
    return txt + (f" e {cent} centavos" if cent else "")


def mostrar_valor(v):
    return "R$ " + f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def periodo_datas(periodo="mes"):
    hoje = agora()
    ini = hoje.replace(hour=0, minute=0, second=0)
    if periodo == "hoje":
        fim = ini + datetime.timedelta(days=1)
    elif periodo == "semana":
        ini -= datetime.timedelta(days=ini.weekday())
        fim = ini + datetime.timedelta(days=7)
    elif periodo == "mes_passado":
        fim = ini.replace(day=1)
        ini = (fim - datetime.timedelta(days=1)).replace(day=1)
    else:  # mês atual
        ini = ini.replace(day=1)
        fim = (ini + datetime.timedelta(days=32)).replace(day=1)
    return ini, fim


def mais_um_mes(data_str, dia_fixo=None):
    d = datetime.datetime.strptime(data_str[:10], "%Y-%m-%d").date()
    ano, mes = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    dia = min(dia_fixo or d.day, calendar.monthrange(ano, mes)[1])
    return datetime.date(ano, mes, dia).strftime("%Y-%m-%d")


class Financas:
    def __init__(self, dados):
        self.d = dados

    # ---------------------------------------------------------------- lançamentos
    def lancar(self, valor, descricao="", tipo="saida", categoria=None, forma="", data=None):
        valor = abs(float(valor))
        tipo = "entrada" if tipo == "entrada" else "saida"
        categoria = categoria or categorizar(descricao, tipo)
        data = data or agora().strftime(FMT)
        self.d._exec("INSERT INTO lancamentos (data, tipo, valor, categoria, descricao, forma, criado) VALUES (?,?,?,?,?,?,?)",
                     (data, tipo, valor, categoria, descricao.strip(), forma, agora().strftime(FMT)))
        return categoria

    def lancamentos(self, periodo="mes", categoria=None, tipo=None):
        ini, fim = periodo_datas(periodo)
        sql = "SELECT * FROM lancamentos WHERE apagado=0 AND data >= ? AND data < ?"
        args = [ini.strftime(FMT), fim.strftime(FMT)]
        if categoria:
            sql += " AND lower(categoria) = lower(?)"
            args.append(categoria)
        if tipo:
            sql += " AND tipo = ?"
            args.append(tipo)
        return self.d._todos(sql + " ORDER BY data DESC", args)

    def resumo(self, periodo="mes"):
        itens = self.lancamentos(periodo)
        entradas = sum(i["valor"] for i in itens if i["tipo"] == "entrada")
        saidas = sum(i["valor"] for i in itens if i["tipo"] == "saida")
        por_cat = {}
        for i in itens:
            if i["tipo"] == "saida":
                por_cat[i["categoria"]] = por_cat.get(i["categoria"], 0) + i["valor"]
        return {"entradas": entradas, "saidas": saidas, "saldo": entradas - saidas,
                "por_categoria": sorted(por_cat.items(), key=lambda x: -x[1]), "quantidade": len(itens)}

    # ---------------------------------------------------------------- orçamento
    def definir_orcamento(self, categoria, limite):
        cat = self._categoria_existente(categoria)
        existe = self.d._todos("SELECT id FROM orcamento WHERE apagado=0 AND lower(categoria)=lower(?)", (cat,))
        if existe:
            self.d._exec("UPDATE orcamento SET limite=? WHERE id=?", (float(limite), existe[0]["id"]))
        else:
            self.d._exec("INSERT INTO orcamento (categoria, limite, criado) VALUES (?,?,?)",
                         (cat, float(limite), agora().strftime(FMT)))
        return cat

    def orcamentos(self):
        gastos = dict(self.resumo("mes")["por_categoria"])
        return [{**o, "gasto": gastos.get(o["categoria"], 0.0)}
                for o in self.d._todos("SELECT * FROM orcamento WHERE apagado=0 ORDER BY categoria")]

    def aviso_orcamento(self, categoria):
        """Depois de um gasto: avisa se a categoria passou de 80% ou 100% do limite."""
        for o in self.orcamentos():
            if o["categoria"].lower() == categoria.lower() and o["limite"] > 0:
                p = o["gasto"] / o["limite"]
                if p >= 1:
                    return (f"Atenção: você estourou o orçamento de {o['categoria']}. Gastou {falar_valor(o['gasto'])} "
                            f"de {falar_valor(o['limite'])}.")
                if p >= 0.8:
                    return (f"Já foi {int(p * 100)} por cento do orçamento de {o['categoria']}. "
                            f"Sobram {falar_valor(o['limite'] - o['gasto'])} até o fim do mês.")
        return ""

    def _categoria_existente(self, nome):
        alvo = _n(nome)
        for cat, _ in CATEGORIAS:
            if _n(cat).startswith(alvo) or alvo in _n(cat):
                return cat
        return categorizar(nome) if categorizar(nome) != "Outros" else nome.strip().capitalize()

    # ---------------------------------------------------------------- contas a pagar
    def nova_conta(self, descricao, valor, vencimento, repetir="nao"):
        self.d._exec("INSERT INTO contas (descricao, valor, vencimento, repetir, categoria, criado) VALUES (?,?,?,?,?,?)",
                     (descricao.strip(), float(valor or 0), vencimento, "mensal" if repetir == "mensal" else "nao",
                      categorizar(descricao) if categorizar(descricao) != "Outros" else "Contas da casa",
                      agora().strftime(FMT)))

    def contas(self, so_abertas=True, dias=None):
        sql = "SELECT * FROM contas WHERE apagado=0"
        args = []
        if so_abertas:
            sql += " AND paga=0"
        if dias is not None:
            sql += " AND vencimento <= ?"
            args.append((agora().date() + datetime.timedelta(days=dias)).strftime("%Y-%m-%d"))
        return self.d._todos(sql + " ORDER BY vencimento", args)

    def achar_conta(self, texto):
        alvo = set(re.findall(r"\w{3,}", _n(texto)))
        melhor, pontos = None, 0
        for c in self.contas():
            p = len(alvo & set(re.findall(r"\w{3,}", _n(c["descricao"]))))
            if p > pontos:
                melhor, pontos = c, p
        return melhor

    def pagar_conta(self, conta, valor=None):
        """Marca paga, lança o gasto e, se for mensal, já cria a do mês que vem."""
        v = float(valor) if valor else conta["valor"]
        self.d._exec("UPDATE contas SET paga=1, valor=? WHERE id=?", (v, conta["id"]))
        self.lancar(v, conta["descricao"], "saida", conta["categoria"])
        if conta["repetir"] == "mensal":
            self.d._exec("INSERT INTO contas (descricao, valor, vencimento, repetir, categoria, criado) VALUES (?,?,?,?,?,?)",
                         (conta["descricao"], conta["valor"], mais_um_mes(conta["vencimento"]), "mensal",
                          conta["categoria"], agora().strftime(FMT)))

    def avisos_do_dia(self):
        """Contas atrasadas, vencendo hoje e amanhã (a agenda chama de manhã)."""
        hoje = agora().date()
        textos = []
        for c in self.contas(dias=1):
            venc = datetime.datetime.strptime(c["vencimento"], "%Y-%m-%d").date()
            valor = f" de {falar_valor(c['valor'])}" if c["valor"] else ""
            if venc < hoje:
                textos.append(f"a conta de {c['descricao']}{valor} está atrasada desde {venc:%d/%m}")
            elif venc == hoje:
                textos.append(f"a conta de {c['descricao']}{valor} vence hoje")
            else:
                textos.append(f"a conta de {c['descricao']}{valor} vence amanhã")
        return textos
