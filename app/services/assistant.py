"""Assistente de consulta: perguntas em português respondidas com os dados da empresa.

Não é inteligência artificial generativa: reconhece temas por palavras-chave e calcula as respostas a partir
dos registos. Só lê dados, respeita as permissões do utilizador e nada é enviado para serviços externos.
"""
import datetime as dt
import re
import statistics
import unicodedata

from app.models import Account, Expense, Invoice
from app.services import accounting as acc
from app.services import finance as fin
from app.services.stock import low_stock
from app.utils.dates import today
from app.utils.money import ZERO, format_money

COUNTED = ("pending", "approved", "partial", "paid")
SUGGESTIONS = ["Qual foi o lucro nos últimos três meses?", "Quais foram as maiores despesas deste mês?",
               "Quais clientes têm pagamentos em atraso?", "Há despesas possivelmente duplicadas?",
               "Há despesas fora do padrão?", "Quanto temos em caixa e bancos?", "O que temos a pagar?",
               "Que produtos têm stock baixo?", "Resumo financeiro"]
NUMBER_WORDS = {"um": 1, "dois": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "doze": 12}


def _plain(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def _period(q):
    """(início, fim, rótulo) a partir de «últimos N meses», «mês passado», «este ano»; senão o mês actual."""
    t = today()
    match = re.search(r"ultimos?\s+(\d{1,2}|" + "|".join(NUMBER_WORDS) + r")\s+meses", q)
    if match:
        n = max(1, min(36, NUMBER_WORDS.get(match[1]) or int(match[1])))
        year, month = divmod(t.year * 12 + t.month - 1 - (n - 1), 12)
        return dt.date(year, month + 1, 1), t, f"nos últimos {n} meses"
    if "mes passado" in q or "mes anterior" in q:
        end = t.replace(day=1) - dt.timedelta(days=1)
        return end.replace(day=1), end, "no mês passado"
    if "ano" in q:
        return dt.date(t.year, 1, 1), t, f"em {t.year}"
    return t.replace(day=1), t, "neste mês"


def _answer(title, text, columns=(), rows=(), note=None):
    return {"title": title, "text": text, "columns": list(columns), "rows": list(rows), "note": note}


def _result(company, q, money):
    start, end, label = _period(q)
    s = acc.financial_summary(company.id, start, end)
    word = "lucro" if s["net_result"] >= 0 else "prejuízo"
    return _answer("Resultado", f"O {word} {label} foi de {money(abs(s['net_result']))}.",
                   ["Indicador", "Valor"], [["Rendimentos", money(s["revenue"])], ["Gastos", money(s["expense"])],
                                            ["Resultado", money(s["net_result"])]],
                   f"Lançamentos contabilizados de {start:%d/%m/%Y} a {end:%d/%m/%Y}, antes de ajustes de fecho.")


def _top_expenses(company, q, money):
    start, end, label = _period(q)
    items = (Expense.query.filter(Expense.company_id == company.id, Expense.status.in_(COUNTED),
                                  Expense.date >= start, Expense.date <= end)
             .order_by(Expense.total.desc()).limit(10).all())
    return _answer("Maiores despesas", f"Maiores despesas registadas {label}." if items
                   else f"Não há despesas registadas {label}.", ["Número", "Data", "Descrição", "Total", "Estado"],
                   [[e.number, f"{e.date:%d/%m/%Y}", e.description, money(e.total), e.status_label] for e in items])


def _overdue(company, q, money):
    t = today()
    items = [i for i in Invoice.query.filter(Invoice.company_id == company.id, Invoice.doc_type.in_(("FT", "ND")),
                                             Invoice.status.in_(("issued", "partial")), Invoice.due_date < t)
             .order_by(Invoice.due_date).all() if i.balance > 0]
    total = sum((i.balance for i in items), ZERO)
    return _answer("Clientes em atraso", f"{len(items)} factura(s) vencida(s), num total de {money(total)}."
                   if items else "Nenhum cliente com facturas vencidas.", ["Cliente", "Factura", "Dias", "Em dívida"],
                   [[i.client.name, i.number, (t - i.due_date).days, money(i.balance)] for i in items])


def _payables(company, q, money):
    items = [e for e in Expense.query.filter(Expense.company_id == company.id,
                                             Expense.status.in_(("approved", "partial")))
             .order_by(Expense.due_date).all() if e.balance > 0]
    total = sum((e.balance for e in items), ZERO)
    return _answer("Contas a pagar", f"Há {money(total)} por pagar em {len(items)} despesa(s) aprovada(s)."
                   if items else "Não há despesas aprovadas por pagar.", ["Despesa", "Fornecedor", "Vence", "Por pagar"],
                   [[e.number, e.supplier.name if e.supplier else "—", f"{e.due_date:%d/%m/%Y}", money(e.balance)]
                    for e in items[:20]])


def _duplicates(company, q, money):
    items = (Expense.query.filter(Expense.company_id == company.id, Expense.status.in_(COUNTED))
             .order_by(Expense.date).all())
    rows, seen = [], []
    for e in items:
        for o in seen:
            same_doc = e.supplier_id and e.supplier_id == o.supplier_id and e.supplier_doc and \
                e.supplier_doc.strip().lower() == (o.supplier_doc or "").strip().lower()
            same_value = e.supplier_id == o.supplier_id and e.total == o.total and (e.date - o.date).days <= 7
            if same_doc or same_value:
                rows.append([o.number, e.number, money(e.total),
                             "Mesmo documento do fornecedor" if same_doc else "Mesmo valor em 7 dias"])
                break
        seen.append(e)
    return _answer("Possíveis duplicações", f"{len(rows)} par(es) a verificar." if rows
                   else "Não encontrei duplicações evidentes nas despesas.", ["Despesa", "Semelhante a", "Valor", "Motivo"],
                   rows[:30], "São indícios para revisão, não confirmam um erro.")


def _outliers(company, q, money):
    start = today() - dt.timedelta(days=365)
    groups = {}
    for e in Expense.query.filter(Expense.company_id == company.id, Expense.status.in_(COUNTED),
                                  Expense.date >= start):
        groups.setdefault(e.expense_account_id, []).append(e)
    rows = []
    for items in groups.values():
        if len(items) < 4:
            continue
        median = statistics.median(e.total for e in items)
        rows += [[e.number, e.description, money(e.total), money(median)] for e in items if e.total > 3 * median]
    return _answer("Despesas fora do padrão", f"{len(rows)} despesa(s) acima do triplo da mediana da sua conta."
                   if rows else "Não encontrei despesas fora do padrão.", ["Despesa", "Descrição", "Valor", "Mediana"],
                   rows[:30], "Últimos 12 meses; só contas com pelo menos 4 despesas.")


def _cash(company, q, money):
    balances = acc.movements(company.id, end=today())
    rows, total = [], ZERO
    for a in Account.query.filter(Account.company_id == company.id, Account.category.in_(("cash", "bank"))) \
            .order_by(Account.code):
        d, c = balances.get(a.id, (ZERO, ZERO))
        if d or c:
            rows.append([f"{a.code} {a.name}", money(d - c)])
            total += d - c
    return _answer("Caixa e bancos", f"O saldo contabilístico disponível é de {money(total)}.", ["Conta", "Saldo"], rows)


def _stock(company, q, money):
    items = low_stock(company.id)
    return _answer("Stock baixo", f"{len(items)} produto(s) no mínimo ou abaixo." if items
                   else "Nenhum produto abaixo do stock mínimo.", ["SKU", "Produto", "Em stock"],
                   [[p.sku, p.name, p.quantity_label] for p in items])


def _summary(company, q, money):
    start, end, label = _period(q)
    s = acc.financial_summary(company.id, start, end)
    _, aging_in = fin.aging(company.id, "client", today())
    top = acc.expense_breakdown(company.id, start, end, limit=4)
    rows = [["Rendimentos", money(s["revenue"])], ["Gastos", money(s["expense"])], ["Resultado", money(s["net_result"])],
            ["Caixa e bancos", money(s["cash"])], ["A receber", money(s["receivables"])],
            ["A pagar", money(s["payables"])], ["Vencido a receber", money(aging_in["total"] - aging_in["current"])]]
    rows += [[f"Gasto: {name}", money(value)] for name, value in top]
    return _answer("Resumo financeiro", f"Situação {label}.", ["Indicador", "Valor"], rows)


# (palavras-chave, permissão necessária, função) — a primeira correspondência vence
INTENTS = [
    (("duplic", "repetid"), "finance.view", _duplicates),
    (("fora do padrao", "anormal", "invulgar", "atipic"), "finance.view", _outliers),
    (("stock", "inventario", "produto"), "stock.view", _stock),
    (("atraso", "vencid", "devedor"), "finance.view", _overdue),
    (("a pagar", "por pagar", "devemos"), "finance.view", _payables),
    (("maiores despesas", "despesas elevadas", "maiores gastos", "despesa"), "finance.view", _top_expenses),
    (("lucro", "prejuizo", "resultado"), "reports.view", _result),
    (("caixa", "banco", "saldo", "dinheiro"), "treasury.view", _cash),
    (("resumo", "desempenho", "situacao"), "reports.view", _summary),
]


def ask(company, user, question: str):
    q = _plain(question or "")

    def money(value):
        return format_money(value, company.currency)

    for words, permission, handler in INTENTS:
        if any(w in q for w in words):
            if not user.can(permission):
                return _answer("Sem permissão", "O seu perfil não tem acesso a esses dados.")
            return handler(company, q, money)
    return _answer("Não percebi a pergunta", "Só respondo sobre os temas das sugestões abaixo.")
