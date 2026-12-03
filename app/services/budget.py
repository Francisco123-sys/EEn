"""Orçamento: execução (previsto vs realizado), desvios, previsões e controlo de despesas."""
import datetime as dt
from decimal import Decimal

from app.models import Budget, BudgetItem
from app.services import accounting as acc
from app.utils.dates import today
from app.utils.money import ZERO


def _actual(company_id, item, start, end):
    mv = acc.movements(company_id, start=start, end=end, exclude_closing=True,
                       cost_center_id=item.cost_center_id).get(item.account_id)
    if not mv:
        return ZERO
    d, c = mv
    return d - c if item.account.type == "expense" else c - d


def months_elapsed(year, ref=None):
    ref = ref or today()
    if ref.year > year:
        return 12
    if ref.year < year:
        return 0
    return ref.month


def execution(budget: Budget, ref=None):
    """Linhas de execução orçamental com desvios e previsão de fecho (extrapolação linear)."""
    ref = ref or today()
    start, end = dt.date(budget.year, 1, 1), dt.date(budget.year, 12, 31)
    elapsed = months_elapsed(budget.year, ref)
    rows = []
    totals = {"expense": {"budget": ZERO, "actual": ZERO, "forecast": ZERO},
              "revenue": {"budget": ZERO, "actual": ZERO, "forecast": ZERO}}
    for item in sorted(budget.items, key=lambda i: i.account.code):
        actual = _actual(budget.company_id, item, start, min(end, ref) if ref.year == budget.year else end)
        prorata = (item.amount * elapsed / 12).quantize(Decimal("0.01")) if elapsed else ZERO
        forecast = (actual * 12 / elapsed).quantize(Decimal("0.01")) if elapsed else ZERO
        pct = int(actual * 100 / item.amount) if item.amount else (100 if actual else 0)
        kind = "revenue" if item.account.type == "revenue" else "expense"
        if kind == "expense":
            alert = "over" if actual > item.amount else ("warn" if prorata and actual > prorata * Decimal("1.10")
                                                         else "ok")
        else:
            alert = "warn" if prorata and actual < prorata * Decimal("0.90") else "ok"
        rows.append({"item": item, "kind": kind, "budget": item.amount, "actual": actual, "prorata": prorata,
                     "deviation": actual - prorata, "pct": pct, "forecast": forecast, "alert": alert})
        t = totals[kind]
        t["budget"] += item.amount
        t["actual"] += actual
        t["forecast"] += forecast
    return rows, totals, elapsed


def approved_budget(company_id, year):
    return Budget.query.filter_by(company_id=company_id, year=year, status="approved").first()


def budget_check(expense):
    """Aviso (não bloqueante) quando a despesa ultrapassa o orçamento aprovado da conta."""
    budget = approved_budget(expense.company_id, expense.date.year)
    if budget is None:
        return None
    items = [i for i in budget.items if i.account_id == expense.expense_account_id
             and (i.cost_center_id in (None, expense.cost_center_id))]
    if not items:
        return "Conta sem dotação no orçamento aprovado."
    item = items[0]
    actual = _actual(expense.company_id, item, dt.date(expense.date.year, 1, 1), dt.date(expense.date.year, 12, 31))
    if actual + expense.net > item.amount:
        return (f"Excede o orçamento da conta {item.account.code}: dotação {item.amount}, realizado {actual}, "
                f"esta despesa {expense.net}.")
    return None


def save_items(budget, form, company_id):
    """Linhas repetidas: bi_account, bi_cost_center, bi_amount."""
    from app.extensions import db
    from app.models import Account, CostCenter
    from app.services.accounting import AccountingError
    from app.utils.money import to_decimal
    if budget.status != "draft":
        raise AccountingError("Orçamentos aprovados não podem ser alterados.")
    seen = set()
    new_items = []
    for n, (aid, cc, amount) in enumerate(zip(form.getlist("bi_account"), form.getlist("bi_cost_center"),
                                               form.getlist("bi_amount")), start=1):
        if not aid and not amount.strip():
            continue
        account = db.session.get(Account, int(aid)) if aid else None
        if account is None or account.company_id != company_id or account.type not in ("expense", "revenue"):
            raise AccountingError(f"Linha {n}: escolha uma conta de gastos ou rendimentos.")
        cc_id = int(cc) if cc else None
        if cc_id:
            ccobj = db.session.get(CostCenter, cc_id)
            if ccobj is None or ccobj.company_id != company_id:
                raise AccountingError(f"Linha {n}: centro de custos inválido.")
        key = (account.id, cc_id)
        if key in seen:
            raise AccountingError(f"Linha {n}: conta/centro de custos repetidos.")
        seen.add(key)
        try:
            value = to_decimal(amount)
        except ValueError as exc:
            raise AccountingError(f"Linha {n}: valor inválido.") from exc
        if value < 0:
            raise AccountingError(f"Linha {n}: o valor não pode ser negativo.")
        new_items.append(BudgetItem(account_id=account.id, cost_center_id=cc_id, amount=value))
    budget.items.clear()
    db.session.flush()
    budget.items.extend(new_items)
