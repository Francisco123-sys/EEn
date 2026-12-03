"""Gestão fiscal configurável: taxas com vigência, escalões, apuramento de IVA e obrigações.

As taxas por omissão são REFERÊNCIAS NÃO VALIDADAS (is_validated=False). O sistema avisa sempre que um cálculo
usa uma taxa não validada; a validação cabe a um profissional qualificado.
"""
import calendar
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func

from app.extensions import db
from app.models import Company, JournalEntry, JournalEntryLine, Tax, TaxObligation
from app.services import accounting as acc
from app.services.accounting import AccountingError, L
from app.services.audit_service import log_action
from app.services.settings import account_code, system_account
from app.utils.money import ZERO, to_decimal

CENT = Decimal("0.01")


def active_tax(company_id, kind, date):
    return (Tax.query.filter(Tax.company_id == company_id, Tax.kind == kind, Tax.is_active.is_(True),
                             Tax.valid_from <= date, (Tax.valid_to.is_(None)) | (Tax.valid_to >= date))
            .order_by(Tax.valid_from.desc()).first())


def require_tax(company_id, kind, date):
    tax = active_tax(company_id, kind, date)
    if tax is None:
        from app.models import TAX_KINDS
        raise AccountingError(f"Não existe imposto «{TAX_KINDS[kind]}» em vigor em {date:%d/%m/%Y}. "
                              "Configure-o em Gestão fiscal › Impostos.")
    return tax


def progressive(amount: Decimal, brackets) -> Decimal:
    """Imposto progressivo por escalões marginais: [{"up_to": "x"|None, "rate": "10"}] ordenados."""
    if amount <= 0 or not brackets:
        return ZERO
    tax, lower = ZERO, ZERO
    for b in brackets:
        upper = Decimal(b["up_to"]) if b.get("up_to") not in (None, "") else None
        rate = Decimal(str(b["rate"])) / 100
        top = amount if upper is None else min(amount, upper)
        if top > lower:
            tax += (top - lower) * rate
        if upper is None or amount <= upper:
            break
        lower = upper
    return tax.quantize(CENT, rounding=ROUND_HALF_UP)


def apply_rate(amount, tax: Tax) -> Decimal:
    return (Decimal(amount) * Decimal(tax.rate) / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def due_date_for(tax: Tax, year, month):
    """Vencimento no mês seguinte ao período: dia tax.due_day (ou último dia do mês)."""
    ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
    last = calendar.monthrange(ny, nm)[1]
    return dt.date(ny, nm, min(tax.due_day or last, last))


REFERENCE_TAXES = [
    # código, nome, tipo, taxa, escalões, dia, conta do sistema, referência
    ("IVA", "IVA — taxa normal", "IVA", "16", None, None, "vat_payable", "Código do IVA (confirmar taxa em vigor)"),
    ("IRPC", "IRPC — taxa geral", "IRPC", "32", None, None, None, "Código do IRPC (confirmar)"),
    ("INSS-T", "INSS — contribuição do trabalhador", "INSS_EMP", "3", None, 10, "inss", "Lei da Protecção Social"),
    ("INSS-E", "INSS — contribuição da entidade", "INSS_ER", "4", None, 10, "inss", "Lei da Protecção Social"),
    ("IRPS", "IRPS — retenção mensal sobre rendimentos do trabalho", "IRPS", None,
     [{"up_to": "20250.00", "rate": "0"}, {"up_to": "35000.00", "rate": "10"}, {"up_to": "70000.00", "rate": "15"},
      {"up_to": "140000.00", "rate": "20"}, {"up_to": "300000.00", "rate": "25"}, {"up_to": None, "rate": "32"}],
     20, "irps", "Escalões ILUSTRATIVOS — substituir pela tabela de retenção oficial em vigor"),
]


def install_reference_taxes(company: Company, valid_from=None):
    """Cria taxas de referência NÃO VALIDADAS. Devem ser confirmadas por um profissional antes de uso real."""
    from app.models import Account
    valid_from = valid_from or dt.date(2020, 1, 1)
    created = 0
    for code, name, kind, rate, brackets, due_day, acc_key, ref in REFERENCE_TAXES:
        if Tax.query.filter_by(company_id=company.id, code=code).first():
            continue
        account = None
        if acc_key:
            account = Account.query.filter_by(company_id=company.id, code=account_code(company.id, acc_key)).first()
        if kind == "IRPC":
            account = Account.query.filter_by(company_id=company.id, code="44.1").first()
        db.session.add(Tax(company_id=company.id, code=code, name=name, kind=kind,
                           rate=Decimal(rate) if rate else None, brackets=brackets, valid_from=valid_from,
                           due_day=due_day, account_id=account.id if account else None, is_validated=False,
                           legal_reference=ref,
                           notes="Valor de referência carregado automaticamente. NÃO VALIDADO."))
        created += 1
    db.session.flush()
    return created


def _vat_movements(company_id, account_id, start, end):
    row = (db.session.query(func.coalesce(func.sum(JournalEntryLine.debit), 0),
                            func.coalesce(func.sum(JournalEntryLine.credit), 0))
           .join(JournalEntry, JournalEntry.id == JournalEntryLine.entry_id)
           .filter(JournalEntry.company_id == company_id, JournalEntry.status.in_(acc.LEDGER_STATUSES),
                   JournalEntryLine.account_id == account_id, JournalEntry.date >= start, JournalEntry.date <= end,
                   (JournalEntry.source_type.is_(None)) | (JournalEntry.source_type != "tax_settlement"))
           .one())
    return to_decimal(Decimal(str(row[0]))), to_decimal(Decimal(str(row[1])))


def vat_figures(company_id, year, month):
    start = dt.date(year, month, 1)
    end = dt.date(year, month, calendar.monthrange(year, month)[1])
    out_d, out_c = _vat_movements(company_id, system_account(company_id, "vat_out").id, start, end)
    in_d, in_c = _vat_movements(company_id, system_account(company_id, "vat_in").id, start, end)
    vat_out, vat_in = out_c - out_d, in_d - in_c
    return vat_out, vat_in, vat_out - vat_in


def vat_summary(company_id, year):
    rows = []
    for m in range(1, 13):
        o, i, n = vat_figures(company_id, year, m)
        settled = JournalEntry.query.filter_by(company_id=company_id, source_type="tax_settlement",
                                               source_id=year * 100 + m).first()
        rows.append({"month": m, "out": o, "in": i, "net": n, "settled": settled})
    return rows


def settle_vat(company, user, year, month):
    """Apuramento mensal do IVA: transfere liquidado e dedutível para IVA a pagar/recuperar e cria a obrigação."""
    tax = require_tax(company.id, "IVA", dt.date(year, month, 1))
    vat_out, vat_in, net = vat_figures(company.id, year, month)
    if vat_out == 0 and vat_in == 0:
        raise AccountingError("Sem movimentos de IVA no período.")
    end = dt.date(year, month, calendar.monthrange(year, month)[1])
    lines = [L(system_account(company.id, "vat_out"), debit=vat_out) if vat_out >= 0
             else L(system_account(company.id, "vat_out"), credit=-vat_out),
             L(system_account(company.id, "vat_in"), credit=vat_in) if vat_in >= 0
             else L(system_account(company.id, "vat_in"), debit=-vat_in)]
    if net > 0:
        lines.append(L(system_account(company.id, "vat_payable"), credit=net))
    elif net < 0:
        lines.append(L(system_account(company.id, "vat_recoverable"), debit=-net))
    entry = acc.auto_post(company, user, end, f"Apuramento de IVA {month:02d}/{year}", lines, "tax_settlement",
                          year * 100 + month, f"IVA {month:02d}/{year}")
    obligation = None
    if net > 0:
        obligation = TaxObligation(company_id=company.id, tax_id=tax.id, description=f"IVA a pagar {month:02d}/{year}",
                                   period_year=year, period_month=month, due_date=due_date_for(tax, year, month),
                                   amount=net, source_type="tax_settlement", source_id=year * 100 + month,
                                   entry_id=entry.id, created_by_id=user.id,
                                   details={"liquidado": str(vat_out), "dedutivel": str(vat_in),
                                            "taxa_validada": tax.is_validated})
        db.session.add(obligation)
    log_action("tax.vat_settlement", "journal_entry", entry.id,
               new={"period": f"{month:02d}/{year}", "out": vat_out, "in": vat_in, "net": net}, user=user,
               company_id=company.id)
    return entry, obligation, tax.is_validated


def pay_obligation(obligation, user, bank, date, reference=None):
    if obligation.status != "pending":
        raise AccountingError("A obrigação não está pendente.")
    if bank.company_id != obligation.company_id:
        raise AccountingError("Conta de tesouraria inválida.")
    account = obligation.tax.account
    if account is None:
        raise AccountingError(f"Defina a conta contabilística do imposto «{obligation.tax.name}».")
    company = db.session.get(Company, obligation.company_id)
    entry = acc.auto_post(company, user, date, f"Pagamento: {obligation.description}",
                          [L(account, debit=obligation.amount), L(bank.account, credit=obligation.amount)],
                          "tax_payment", obligation.id, reference or obligation.description)
    obligation.status = "paid"
    obligation.paid_at = date
    obligation.payment_reference = (reference or "")[:100] or None
    obligation.payment_entry_id = entry.id
    log_action("tax.pay", "tax_obligation", obligation.id, new={"amount": obligation.amount, "date": date},
               user=user, company_id=company.id)
    return entry
