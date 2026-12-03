"""Regras das despesas recorrentes, adiantamentos, empréstimos e devoluções a fornecedores.

O chamador faz commit/rollback, como nos restantes serviços.
"""
import calendar
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.extensions import db
from app.models import (Account, BankAccount, Company, Employee, Loan, LoanInstallment, RecurringExpense,
                        SalaryAdvance, Supplier, SupplierReturn)
from app.services import accounting as acc
from app.services import finance as fin
from app.services import stock as stock_svc
from app.services.accounting import AccountingError, L
from app.services.audit_service import log_action
from app.services.settings import system_account
from app.services.treasury import book_balance
from app.utils.dates import today
from app.utils.money import ZERO, to_decimal

CENT = Decimal("0.01")


def q2(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _money(value, label):
    try:
        return to_decimal(value or 0)
    except ValueError as exc:
        raise AccountingError(f"{label}: valor inválido.") from exc


def _scoped(model, obj_id, company, label):
    obj = db.session.get(model, obj_id) if obj_id else None
    if obj is None or obj.company_id != company.id:
        raise AccountingError(f"{label} inválido(a).")
    return obj


def add_months(date, months, day=None):
    year, month = divmod(date.year * 12 + date.month - 1 + months, 12)
    return dt.date(year, month + 1, min(day or date.day, calendar.monthrange(year, month + 1)[1]))


# ================================================================ despesas recorrentes

def create_recurring(company, user, data):
    account = _scoped(Account, data.get("expense_account_id"), company, "Conta de gastos")
    if account.type != "expense" or not account.allows_posting:
        raise AccountingError("Escolha uma conta de gastos de movimento.")
    supplier = _scoped(Supplier, data["supplier_id"], company, "Fornecedor") if data.get("supplier_id") else None
    net, tax = _money(data.get("net"), "Valor"), _money(data.get("tax_amount"), "IVA")
    description = (data.get("description") or "").strip()[:250]
    start, due_days = data.get("start"), data.get("due_days") or 0
    if not description or net <= 0 or tax < 0 or start is None or not 0 <= due_days <= 365:
        raise AccountingError("Indique descrição, valor positivo, data da primeira despesa e prazo até 365 dias.")
    item = RecurringExpense(company_id=company.id, description=description, expense_account_id=account.id,
                            supplier_id=supplier.id if supplier else None, net=net, tax_amount=tax,
                            day_of_month=start.day, due_days=due_days, next_date=start, created_by_id=user.id)
    db.session.add(item)
    db.session.flush()
    log_action("recurring.create", "recurring_expense", item.id, new={"description": description, "net": net},
               user=user, company_id=company.id)
    return item


def generate_recurring(company, until=None):
    """Cria as despesas em falta até à data (rascunhos). Devolve o número criado."""
    until = until or today()
    created = 0
    for item in (RecurringExpense.query.filter_by(company_id=company.id, is_active=True)
                 .with_for_update().all()):
        for _ in range(24):  # limite de segurança para modelos muito atrasados
            if item.next_date > until:
                break
            date = item.next_date
            fin.save_expense(company, item.created_by, None, {
                "supplier_id": item.supplier_id, "supplier_doc": None, "date": date,
                "due_date": date + dt.timedelta(days=item.due_days),
                "description": f"{item.description} ({date:%m/%Y})", "expense_account_id": item.expense_account_id,
                "cost_center_id": None, "net": item.net, "tax_amount": item.tax_amount})
            item.next_date = add_months(date, 1, item.day_of_month)
            created += 1
    return created


# ================================================================ adiantamentos salariais

def grant_advance(company, user, employee_id, date, amount, installment, bank_account_id, notes=None):
    employee = _scoped(Employee, employee_id, company, "Colaborador")
    bank = _scoped(BankAccount, bank_account_id, company, "Conta de tesouraria")
    amount, installment = _money(amount, "Valor"), _money(installment, "Prestação")
    if not employee.is_active:
        raise AccountingError("O colaborador está inactivo.")
    if amount <= 0 or installment <= 0 or installment > amount:
        raise AccountingError("O valor e a prestação têm de ser positivos; a prestação não pode exceder o valor.")
    if book_balance(bank, date) < amount:
        raise AccountingError(f"Saldo insuficiente em {bank.name}.")
    advance = SalaryAdvance(company_id=company.id, employee_id=employee.id, date=date, amount=amount,
                            installment=installment, notes=(notes or "").strip()[:300] or None,
                            created_by_id=user.id)
    db.session.add(advance)
    db.session.flush()
    entry = acc.auto_post(company, user, date, f"Adiantamento salarial — {employee.name}",
                          [L(system_account(company.id, "advances"), debit=amount, description=employee.name),
                           L(bank.account, credit=amount)], "advance", advance.id, f"ADT {employee.code}")
    advance.entry_id = entry.id
    log_action("advance.grant", "salary_advance", advance.id, new={"employee": employee.name, "amount": amount},
               user=user, company_id=company.id)
    return advance


def _open_advances(employee_id, date):
    return [a for a in SalaryAdvance.query.filter(SalaryAdvance.employee_id == employee_id, SalaryAdvance.date <= date)
            .order_by(SalaryAdvance.date, SalaryAdvance.id) if a.outstanding > 0]


def advance_due(employee_id, date):
    """Valor a descontar na folha do mês."""
    return sum((min(a.installment, a.outstanding) for a in _open_advances(employee_id, date)), ZERO)


def recover_advances(item, date):
    """Na contabilização da folha: abate o desconto aos adiantamentos, do mais antigo para o mais recente."""
    remaining = item.advance_deduction
    for advance in _open_advances(item.employee_id, date):
        part = min(remaining, advance.installment, advance.outstanding)
        advance.recovered += part
        remaining -= part
        if remaining <= 0:
            break
    if remaining > 0:
        raise AccountingError(f"{item.employee.name}: o desconto de adiantamento já não corresponde ao saldo em "
                              "dívida. Elimine a folha e crie-a de novo.")


# ================================================================ empréstimos obtidos

def schedule(principal, annual_rate, months, start):
    """Prestações constantes (sistema francês). A última absorve os arredondamentos."""
    rate = Decimal(annual_rate) / 100 / 12
    payment = q2(principal / months) if rate == 0 else q2(principal * rate / (1 - (1 + rate) ** -months))
    balance, rows = principal, []
    for n in range(1, months + 1):
        interest = q2(balance * rate)
        part = balance if n == months else min(balance, payment - interest)
        rows.append((n, add_months(start, n), part, interest))
        balance -= part
    return rows


def create_loan(company, user, data):
    bank = _scoped(BankAccount, data.get("bank_account_id"), company, "Conta de tesouraria")
    principal = _money(data.get("principal"), "Capital")
    try:
        rate = Decimal(str(data.get("annual_rate") or "0").replace(",", "."))
    except InvalidOperation as exc:
        raise AccountingError("Taxa de juro inválida.") from exc
    months, date = data.get("months") or 0, data.get("date")
    lender = (data.get("lender") or "").strip()[:200]
    if not lender or date is None or principal <= 0 or not (0 <= rate <= 200) or not (1 <= months <= 480):
        raise AccountingError("Indique credor, data, capital positivo, taxa anual (0–200%) e prazo (1–480 meses).")
    loan = Loan(company_id=company.id, lender=lender, reference=(data.get("reference") or "").strip()[:100] or None,
                date=date, principal=principal, annual_rate=rate, months=months, bank_account_id=bank.id,
                created_by_id=user.id)
    for number, due, part, interest in schedule(principal, rate, months, date):
        loan.installments.append(LoanInstallment(number=number, due_date=due, principal=part, interest=interest))
    db.session.add(loan)
    db.session.flush()
    entry = acc.auto_post(company, user, date, f"Empréstimo obtido — {lender}",
                          [L(bank.account, debit=principal),
                           L(system_account(company.id, "loans"), credit=principal, description=lender)],
                          "loan", loan.id, loan.reference or f"EMP {loan.id}")
    loan.entry_id = entry.id
    log_action("loan.create", "loan", loan.id, new={"lender": lender, "principal": principal}, user=user,
               company_id=company.id)
    return loan


def pay_installment(loan, user, bank_account_id, date):
    company = db.session.get(Company, loan.company_id)
    bank = _scoped(BankAccount, bank_account_id, company, "Conta de tesouraria")
    item = loan.next_installment
    if item is None:
        raise AccountingError("O empréstimo já está liquidado.")
    if date < loan.date:
        raise AccountingError("A data do pagamento é anterior ao empréstimo.")
    if book_balance(bank, date) < item.total:
        raise AccountingError(f"Saldo insuficiente em {bank.name}.")
    entry = acc.auto_post(company, user, date, f"Prestação {item.number}/{loan.months} — {loan.lender}",
                          [L(system_account(company.id, "loans"), debit=item.principal),
                           L(system_account(company.id, "interest_expense"), debit=item.interest),
                           L(bank.account, credit=item.total)], "loan_pay", item.id, loan.reference)
    item.paid_date, item.entry_id = date, entry.id
    log_action("loan.pay", "loan", loan.id, new={"installment": item.number, "total": item.total}, user=user,
               company_id=company.id)
    return item


# ================================================================ devoluções a fornecedores

def returnable(expense):
    """{product_id: {product, quantity, net}} ainda por devolver."""
    out = {}
    for i in expense.items:
        row = out.setdefault(i.product_id, {"product": i.product, "quantity": Decimal(0), "net": ZERO})
        row["quantity"] += i.quantity
        row["net"] += i.total
    for ret in expense.returns:
        for line in ret.lines:
            row = out[line["product_id"]]
            row["quantity"] -= Decimal(line["quantity"])
            row["net"] -= Decimal(line["net"])
    return out


def return_to_supplier(expense, user, date, quantities, reason):
    """quantities: {product_id: quantidade}. Abate na dívida ao fornecedor."""
    company = db.session.get(Company, expense.company_id)
    reason = (reason or "").strip()[:300]
    if not expense.items or expense.status not in ("approved", "partial"):
        raise AccountingError("Só compras de mercadorias aprovadas e ainda não liquidadas admitem devolução.")
    if len(reason) < 5:
        raise AccountingError("Indique o motivo da devolução.")
    if date < expense.date:
        raise AccountingError("A data da devolução é anterior à compra.")
    available = returnable(expense)
    chosen = []
    for product_id, raw in quantities.items():
        quantity = stock_svc.to_quantity(raw or "0")
        if quantity == 0:
            continue
        row = available.get(product_id)
        if row is None or quantity < 0 or quantity > row["quantity"]:
            raise AccountingError("Quantidade a devolver superior à comprada e ainda não devolvida.")
        net = row["net"] if quantity == row["quantity"] else q2(row["net"] * quantity / row["quantity"])
        chosen.append((product_id, quantity, net))
    if not chosen:
        raise AccountingError("Indique pelo menos uma quantidade a devolver.")
    net = sum((c[2] for c in chosen), ZERO)
    previous_tax = sum((r.tax_amount for r in expense.returns), ZERO)
    previous_net = sum((r.net for r in expense.returns), ZERO)
    tax = (expense.tax_amount - previous_tax if previous_net + net >= expense.net
           else q2(expense.tax_amount * net / expense.net))
    total = net + tax
    if total > expense.balance:
        raise AccountingError(f"A devolução ({total}) excede o valor ainda por pagar ({expense.balance}). "
                              "Reembolsos de compras já pagas não são suportados.")
    ret = SupplierReturn(company_id=company.id, expense_id=expense.id, date=date, reason=reason, net=net,
                         tax_amount=tax, total=total, created_by_id=user.id,
                         lines=[{"product_id": p, "quantity": str(q), "net": str(n)} for p, q, n in chosen])
    db.session.add(ret)
    db.session.flush()
    cost, movements = ZERO, []
    for product_id, quantity, _ in chosen:
        movement = stock_svc.issue_to_supplier(company.id, user, product_id, date, quantity, ret.id, reason)
        movements.append(movement)
        cost += -movement.value
    # O stock sai ao custo médio; a diferença para o preço de compra é um ganho ou uma perda.
    difference = net - cost
    lines = [L(system_account(company.id, "payable"), debit=total, description=expense.supplier.name),
             L(system_account(company.id, "inventory"), credit=cost),
             L(system_account(company.id, "vat_in"), credit=tax)]
    if difference > 0:
        lines.append(L(system_account(company.id, "other_revenue"), credit=difference))
    elif difference < 0:
        lines.append(L(system_account(company.id, "inventory_loss"), debit=-difference))
    entry = acc.auto_post(company, user, date, f"Devolução ao fornecedor — {expense.number}", lines, "supret",
                          ret.id, expense.supplier_doc or expense.number)
    ret.entry_id = entry.id
    for movement in movements:
        movement.entry_id = entry.id
    expense.credited_amount = (expense.credited_amount or ZERO) + total
    fin._refresh_expense_status(expense)
    log_action("expense.return", "expense", expense.id, new={"total": total}, details=reason, user=user,
               company_id=company.id)
    return ret
