"""Processamento salarial mensal: cálculo, aprovação, contabilização, obrigações e pagamento."""
import calendar
import datetime as dt
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from app.extensions import db
from app.models import Company, Employee, Payroll, PayrollItem, TaxObligation, utcnow
from app.services import accounting as acc
from app.services import commitments
from app.services.accounting import AccountingError, L
from app.services.audit_service import log_action
from app.services.notifications import notify, users_with_permission
from app.services.settings import get_decimal, system_account
from app.services.tax import apply_rate, due_date_for, progressive, require_tax
from app.utils.money import ZERO, to_decimal

CENT = Decimal("0.01")


def q2(v):
    return Decimal(v).quantize(CENT, rounding=ROUND_HALF_UP)


def period_bounds(year, month):
    return dt.date(year, month, 1), dt.date(year, month, calendar.monthrange(year, month)[1])


def create_payroll(company, user, year, month):
    if Payroll.query.filter_by(company_id=company.id, year=year, month=month).first():
        raise AccountingError(f"Já existe folha salarial para {month:02d}/{year}.")
    start, end = period_bounds(year, month)
    employees = Employee.query.filter(Employee.company_id == company.id, Employee.is_active.is_(True),
                                      Employee.hire_date <= end,
                                      (Employee.end_date.is_(None)) | (Employee.end_date >= start)).all()
    if not employees:
        raise AccountingError("Não existem colaboradores activos no período.")
    payroll = Payroll(company_id=company.id, year=year, month=month, created_by_id=user.id)
    db.session.add(payroll)
    for e in employees:
        payroll.items.append(PayrollItem(employee_id=e.id, base_salary=e.base_salary, allowances=e.allowances))
    db.session.flush()
    calculate(payroll)
    log_action("payroll.create", "payroll", payroll.id, new={"period": payroll.label, "employees": len(employees)},
               user=user, company_id=company.id)
    return payroll


def calculate(payroll):
    date = dt.date(payroll.year, payroll.month, 1)
    cid = payroll.company_id
    inss_emp = require_tax(cid, "INSS_EMP", date)
    inss_er = require_tax(cid, "INSS_ER", date)
    irps = require_tax(cid, "IRPS", date)
    days = get_decimal(cid, "working_days_month")
    hours = get_decimal(cid, "working_hours_day")
    mult = get_decimal(cid, "overtime_multiplier")
    for it in payroll.items:
        daily = it.base_salary / days
        it.overtime_amount = q2(it.overtime_hours * daily / hours * mult)
        it.absence_deduction = q2(min(it.absence_days, days) * daily)
        it.gross = q2(it.base_salary + it.allowances + it.overtime_amount - it.absence_deduction)
        it.inss_employee = apply_rate(it.gross, inss_emp)
        it.irps = progressive(it.gross - it.inss_employee, irps.brackets or [])
        it.net = q2(it.gross - it.inss_employee - it.irps - it.other_deductions)
        if it.net < 0:
            raise AccountingError(f"{it.employee.name}: o salário líquido fica negativo; reveja os descontos.")
        it.inss_employer = apply_rate(it.gross, inss_er)
        # adiantamentos: nunca deixam o líquido negativo
        it.advance_deduction = min(commitments.advance_due(it.employee_id,
                                                           period_bounds(payroll.year, payroll.month)[1]), it.net)
        it.net = q2(it.net - it.advance_deduction)
    payroll.gross_total = sum((i.gross for i in payroll.items), ZERO)
    payroll.net_total = sum((i.net for i in payroll.items), ZERO)
    payroll.employer_total = sum((i.inss_employer for i in payroll.items), ZERO)
    payroll.calc_warnings = [f"Taxa «{t.name}» ainda não validada por um profissional."
                             for t in (inss_emp, inss_er, irps) if not t.is_validated] or None


def update_variables(payroll, form):
    if payroll.status != "draft":
        raise AccountingError("Só folhas em preparação podem ser alteradas.")
    for it in payroll.items:
        try:
            it.overtime_hours = Decimal(form.get(f"ot_{it.id}", "0").replace(",", ".") or "0")
            it.absence_days = Decimal(form.get(f"abs_{it.id}", "0").replace(",", ".") or "0")
            it.other_deductions = to_decimal(form.get(f"ded_{it.id}", "0") or "0")
        except Exception as exc:  # noqa: BLE001
            raise AccountingError(f"{it.employee.name}: valores inválidos.") from exc
        if it.overtime_hours < 0 or it.absence_days < 0 or it.other_deductions < 0:
            raise AccountingError(f"{it.employee.name}: os valores não podem ser negativos.")
    calculate(payroll)


def approve_payroll(payroll, user):
    if payroll.status != "draft":
        raise AccountingError("A folha não está em preparação.")
    if payroll.created_by_id == user.id:
        raise AccountingError("Segregação de funções: a folha tem de ser aprovada por outra pessoa.")
    calculate(payroll)
    payroll.status = "approved"
    payroll.approved_by_id = user.id
    payroll.approved_at = utcnow()
    log_action("payroll.approve", "payroll", payroll.id, new={"gross": payroll.gross_total}, user=user,
               company_id=payroll.company_id)
    notify(users_with_permission(payroll.company_id, "payroll.manage"), payroll.company_id,
           f"Folha salarial {payroll.label} aprovada", "Pronta para contabilizar.", f"/salarios/folhas/{payroll.id}",
           "success", exclude_id=user.id)


def post_payroll(payroll, user):
    """Lançamento: gastos com pessoal e encargos / remunerações a pagar, IRPS e INSS; cria as obrigações fiscais."""
    if payroll.status != "approved":
        raise AccountingError("A folha tem de estar aprovada.")
    company = db.session.get(Company, payroll.company_id)
    _, end = period_bounds(payroll.year, payroll.month)
    irps_total = sum((i.irps for i in payroll.items), ZERO)
    inss_total = sum((i.inss_employee + i.inss_employer for i in payroll.items), ZERO)
    by_cc = defaultdict(lambda: [ZERO, ZERO])
    for it in payroll.items:
        cc = it.employee.cost_center_id
        by_cc[cc][0] += it.gross
        by_cc[cc][1] += it.inss_employer
    lines = []
    for cc, (gross, employer) in by_cc.items():
        lines.append(L(system_account(company.id, "salary_expense"), debit=gross, cost_center_id=cc))
        lines.append(L(system_account(company.id, "social_charges"), debit=employer, cost_center_id=cc))
    lines += [L(system_account(company.id, "salaries_payable"), credit=payroll.net_total),
              L(system_account(company.id, "irps"), credit=irps_total),
              L(system_account(company.id, "inss"), credit=inss_total)]
    other = sum((i.other_deductions for i in payroll.items), ZERO)
    if other:
        lines.append(L(system_account(company.id, "salaries_payable"), credit=other,
                       description="Outros descontos a entregar a terceiros"))
    advances = sum((i.advance_deduction for i in payroll.items), ZERO)
    if advances:
        for it in payroll.items:
            if it.advance_deduction:
                commitments.recover_advances(it, end)
        lines.append(L(system_account(company.id, "advances"), credit=advances,
                       description="Recuperação de adiantamentos"))
    entry = acc.auto_post(company, user, end, f"Processamento salarial {payroll.label}", lines, "payroll",
                          payroll.id, f"FOLHA {payroll.label}", approver=payroll.approved_by)
    payroll.entry_id = entry.id
    payroll.status = "posted"
    date = dt.date(payroll.year, payroll.month, 1)
    for kind, amount, label in (("IRPS", irps_total, "Retenções de IRPS"),
                                ("INSS_EMP", inss_total, "Contribuições INSS (trabalhador + entidade)")):
        if amount <= 0:
            continue
        tax = require_tax(company.id, kind, date)
        db.session.add(TaxObligation(company_id=company.id, tax_id=tax.id, description=f"{label} {payroll.label}",
                                     period_year=payroll.year, period_month=payroll.month,
                                     due_date=due_date_for(tax, payroll.year, payroll.month), amount=amount,
                                     source_type="payroll", source_id=payroll.id, entry_id=entry.id,
                                     created_by_id=user.id))
    log_action("payroll.post", "payroll", payroll.id, new={"entry": entry.reference}, user=user,
               company_id=company.id)
    return entry


def pay_salaries(payroll, user, bank, date):
    if payroll.status != "posted":
        raise AccountingError("A folha tem de estar contabilizada.")
    if bank.company_id != payroll.company_id:
        raise AccountingError("Conta de tesouraria inválida.")
    company = db.session.get(Company, payroll.company_id)
    from app.services.treasury import book_balance
    if book_balance(bank, date) < payroll.net_total:
        raise AccountingError(f"Saldo insuficiente em {bank.name}.")
    entry = acc.auto_post(company, user, date, f"Pagamento de salários {payroll.label}",
                          [L(system_account(company.id, "salaries_payable"), debit=payroll.net_total),
                           L(bank.account, credit=payroll.net_total)], "salary_payment", payroll.id,
                          f"SAL {payroll.label}")
    payroll.payment_entry_id = entry.id
    payroll.status = "paid"
    log_action("payroll.pay", "payroll", payroll.id, new={"bank": bank.name, "amount": payroll.net_total},
               user=user, company_id=company.id)
    return entry


def cost_by_department(payroll):
    out = defaultdict(lambda: ZERO)
    for it in payroll.items:
        name = it.employee.department.name if it.employee.department else "Sem departamento"
        out[name] += it.gross + it.inss_employer
    return sorted(out.items(), key=lambda kv: kv[1], reverse=True)
