"""Regras de negócio do núcleo contabilístico (método das partidas dobradas).

Todas as funções que alteram dados deixam a transacção aberta: o chamador faz
commit (ou rollback) para que a operação e o registo no audit trail sejam atómicos.
"""
import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import extract, func

from app.extensions import db
from app.models import Account, Company, CostCenter, FiscalPeriod, JournalEntry, JournalEntryLine, utcnow
from app.services.audit_service import log_action, snapshot
from app.services.notifications import notify, users_with_permission
from app.utils.money import ZERO, to_decimal

# Estados cujo efeito está reflectido nos saldos. Um lançamento estornado continua a
# contar; o estorno (lançamento simétrico, contabilizado) anula o seu efeito.
LEDGER_STATUSES = ("posted", "reversed")


class AccountingError(Exception):
    """Violação de regra contabilística, apresentada ao utilizador."""


# ------------------------------------------------------------------ períodos

def get_period(company: Company, date: dt.date, create=True) -> FiscalPeriod | None:
    period = FiscalPeriod.query.filter_by(company_id=company.id, year=date.year, month=date.month).first()
    if period is None and create:
        period = FiscalPeriod(company_id=company.id, year=date.year, month=date.month, status="open")
        db.session.add(period)
        db.session.flush()
    return period


def require_open_period(company: Company, date: dt.date) -> FiscalPeriod:
    period = get_period(company, date)
    if period.is_closed:
        raise AccountingError(f"O período {period.label} está encerrado. Não são permitidas alterações.")
    return period


def close_period(period: FiscalPeriod, user):
    if period.is_closed:
        raise AccountingError("O período já está encerrado.")
    open_entries = JournalEntry.query.filter(
        JournalEntry.period_id == period.id,
        JournalEntry.status.in_(("draft", "pending", "approved")),
    ).count()
    if open_entries:
        raise AccountingError(
            f"Existem {open_entries} lançamento(s) por contabilizar em {period.label}. "
            "Contabilize-os ou elimine os rascunhos antes de encerrar.")
    period.status = "closed"
    period.closed_at = utcnow()
    period.closed_by_id = user.id
    log_action("period.close", "fiscal_period", period.id, new={"period": period.label}, user=user,
               company_id=period.company_id)


def reopen_period(period: FiscalPeriod, user, reason: str):
    if not period.is_closed:
        raise AccountingError("O período não está encerrado.")
    if not reason or len(reason.strip()) < 10:
        raise AccountingError("Indique uma justificação (mínimo 10 caracteres) para reabrir o período.")
    period.status = "open"
    period.closed_at = None
    period.closed_by_id = None
    log_action("period.reopen", "fiscal_period", period.id, new={"period": period.label}, details=reason,
               user=user, company_id=period.company_id)


# ------------------------------------------------------------------ lançamentos

@dataclass
class LineInput:
    account_id: int
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    description: str | None = None
    cost_center_id: int | None = None


def parse_lines(form) -> list[LineInput]:
    """Lê as linhas do formulário (campos repetidos line_account[] etc.)."""
    accounts = form.getlist("line_account")
    debits = form.getlist("line_debit")
    credits = form.getlist("line_credit")
    descs = form.getlist("line_description")
    ccs = form.getlist("line_cost_center")
    lines = []
    for i, acc in enumerate(accounts):
        debit_raw = debits[i] if i < len(debits) else ""
        credit_raw = credits[i] if i < len(credits) else ""
        if not acc and not debit_raw.strip() and not credit_raw.strip():
            continue  # linha vazia
        if not acc:
            raise AccountingError(f"Linha {i + 1}: seleccione a conta.")
        try:
            debit, credit = to_decimal(debit_raw), to_decimal(credit_raw)
        except ValueError as exc:
            raise AccountingError(f"Linha {i + 1}: {exc}") from exc
        cc = ccs[i] if i < len(ccs) and ccs[i] else None
        lines.append(LineInput(
            account_id=int(acc), debit=debit, credit=credit,
            description=(descs[i].strip()[:200] if i < len(descs) and descs[i] else None),
            cost_center_id=int(cc) if cc else None,
        ))
    return lines


def validate_lines(company: Company, lines: list[LineInput]):
    if len(lines) < 2:
        raise AccountingError("Um lançamento precisa de pelo menos duas linhas (débito e crédito).")
    total_debit = total_credit = ZERO
    for n, line in enumerate(lines, start=1):
        if line.debit < 0 or line.credit < 0:
            raise AccountingError(f"Linha {n}: os valores não podem ser negativos.")
        if (line.debit > 0) == (line.credit > 0):
            raise AccountingError(f"Linha {n}: indique um valor a débito OU a crédito (não ambos, nem nenhum).")
        account = db.session.get(Account, line.account_id)
        if account is None or account.company_id != company.id:
            raise AccountingError(f"Linha {n}: conta inexistente.")
        if not account.is_active:
            raise AccountingError(f"Linha {n}: a conta {account.code} está desactivada.")
        if not account.allows_posting:
            raise AccountingError(f"Linha {n}: a conta {account.code} é de agregação; use uma subconta de movimento.")
        if line.cost_center_id:
            cc = db.session.get(CostCenter, line.cost_center_id)
            if cc is None or cc.company_id != company.id:
                raise AccountingError(f"Linha {n}: centro de custos inválido.")
        total_debit += line.debit
        total_credit += line.credit
    if total_debit != total_credit:
        raise AccountingError(
            f"Lançamento desequilibrado: débitos {total_debit} ≠ créditos {total_credit} "
            f"(diferença {total_debit - total_credit}).")
    return total_debit


def next_reference(company: Company, year: int, prefix="LC") -> str:
    # Bloqueia a linha da empresa (PostgreSQL) para evitar referências duplicadas em concorrência.
    db.session.query(Company).filter(Company.id == company.id).with_for_update().one()
    like = f"{prefix}-{year}-%"
    last = (db.session.query(JournalEntry.reference)
            .filter(JournalEntry.company_id == company.id, JournalEntry.reference.like(like))
            .order_by(JournalEntry.reference.desc()).first())
    seq = int(last[0].rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}-{year}-{seq:05d}"


def _set_lines(entry: JournalEntry, lines: list[LineInput]):
    entry.lines.clear()
    db.session.flush()
    for pos, line in enumerate(lines):
        entry.lines.append(JournalEntryLine(
            account_id=line.account_id, debit=line.debit, credit=line.credit,
            description=line.description, cost_center_id=line.cost_center_id, position=pos,
        ))


ENTRY_FIELDS = ("reference", "date", "description", "document_ref", "status", "entry_type")


def _lines_snapshot(entry):
    return [{"account": l.account.code if l.account else l.account_id, "debit": str(l.debit),
             "credit": str(l.credit)} for l in entry.lines]


def create_entry(company, user, date, description, lines, document_ref=None, entry_type="normal"):
    if not description or not description.strip():
        raise AccountingError("A descrição é obrigatória.")
    period = require_open_period(company, date)
    validate_lines(company, lines)
    entry = JournalEntry(
        company_id=company.id, period_id=period.id, date=date,
        reference=next_reference(company, date.year),
        description=description.strip()[:300], document_ref=(document_ref or "").strip()[:120] or None,
        status="draft", entry_type=entry_type, created_by_id=user.id,
    )
    db.session.add(entry)
    _set_lines(entry, lines)
    db.session.flush()
    log_action("entry.create", "journal_entry", entry.id,
               new={**snapshot(entry, ENTRY_FIELDS), "lines": _lines_snapshot(entry)},
               user=user, company_id=company.id)
    return entry


def update_entry(entry, user, date, description, lines, document_ref=None):
    if not entry.is_editable:
        raise AccountingError("Só é possível editar lançamentos em rascunho.")
    company = db.session.get(Company, entry.company_id)
    old = {**snapshot(entry, ENTRY_FIELDS), "lines": _lines_snapshot(entry)}
    period = require_open_period(company, date)
    validate_lines(company, lines)
    entry.period_id = period.id
    entry.date = date
    entry.description = description.strip()[:300]
    entry.document_ref = (document_ref or "").strip()[:120] or None
    _set_lines(entry, lines)
    db.session.flush()
    db.session.refresh(entry)
    log_action("entry.update", "journal_entry", entry.id, old=old,
               new={**snapshot(entry, ENTRY_FIELDS), "lines": _lines_snapshot(entry)},
               user=user, company_id=entry.company_id)
    return entry


def delete_entry(entry, user):
    if entry.status != "draft":
        raise AccountingError("Apenas rascunhos podem ser eliminados. Lançamentos contabilizados são corrigidos por estorno.")
    log_action("entry.delete", "journal_entry", entry.id,
               old={**snapshot(entry, ENTRY_FIELDS), "lines": _lines_snapshot(entry)},
               user=user, company_id=entry.company_id)
    db.session.delete(entry)


def _transition(entry, user, expected, new_status, action, details=None):
    if entry.status != expected:
        raise AccountingError(
            f"Operação inválida: o lançamento está «{entry.status_label}».")
    old = entry.status
    entry.status = new_status
    log_action(action, "journal_entry", entry.id, old={"status": old}, new={"status": new_status},
               details=details, user=user, company_id=entry.company_id)


def _entry_link(entry):
    return f"/contabilidade/lancamentos/{entry.id}"


def submit_entry(entry, user):
    if not entry.is_balanced:
        raise AccountingError("O lançamento não está equilibrado.")
    require_open_period(db.session.get(Company, entry.company_id), entry.date)
    _transition(entry, user, "draft", "pending", "entry.submit")
    entry.submitted_at = utcnow()
    notify(users_with_permission(entry.company_id, "accounting.approve"), entry.company_id,
           f"Lançamento {entry.reference} aguarda aprovação", entry.description, _entry_link(entry),
           "warning", exclude_id=user.id)


def approve_entry(entry, user):
    if entry.created_by_id == user.id:
        raise AccountingError("Segregação de funções: não pode aprovar um lançamento criado por si.")
    _transition(entry, user, "pending", "approved", "entry.approve")
    entry.approved_by_id = user.id
    entry.approved_at = utcnow()
    notify(users_with_permission(entry.company_id, "accounting.post") + [entry.created_by], entry.company_id,
           f"Lançamento {entry.reference} aprovado", "Pronto para contabilizar.", _entry_link(entry),
           "success", exclude_id=user.id)


def reject_entry(entry, user, reason):
    if not reason or not reason.strip():
        raise AccountingError("Indique o motivo da rejeição.")
    _transition(entry, user, "pending", "draft", "entry.reject", details=reason)
    entry.submitted_at = None
    notify([entry.created_by], entry.company_id, f"Lançamento {entry.reference} devolvido", reason[:500],
           _entry_link(entry), "danger", exclude_id=user.id)


def post_entry(entry, user):
    company = db.session.get(Company, entry.company_id)
    require_open_period(company, entry.date)
    if not entry.is_balanced:
        raise AccountingError("O lançamento não está equilibrado.")
    if entry.approved_by_id == user.id and entry.created_by_id == user.id:
        raise AccountingError("Segregação de funções violada.")
    _transition(entry, user, "approved", "posted", "entry.post")
    entry.posted_by_id = user.id
    entry.posted_at = utcnow()


def L(account, debit=ZERO, credit=ZERO, description=None, cost_center_id=None):
    """Atalho para linhas de contabilizações automáticas (aceita Account ou id)."""
    return LineInput(account_id=account.id if hasattr(account, "id") else account, debit=to_decimal(debit),
                     credit=to_decimal(credit), description=description, cost_center_id=cost_center_id)


def compact_lines(lines):
    """Remove linhas a zero (ex.: IVA nulo)."""
    return [l for l in lines if l.debit > 0 or l.credit > 0]


def auto_post(company, user, date, description, lines, source_type, source_id, document_ref=None,
              approver=None, entry_type="auto"):
    """Lançamento gerado por um módulo a partir de uma operação já autorizada.

    Fica contabilizado de imediato e ligado à origem; a restrição única (empresa, origem) impede duplicados.
    """
    if source_type and JournalEntry.query.filter_by(company_id=company.id, source_type=source_type,
                                                     source_id=source_id).first():
        raise AccountingError("Esta operação já foi contabilizada (lançamento duplicado evitado).")
    lines = compact_lines(lines)
    period = require_open_period(company, date)
    validate_lines(company, lines)
    approver = approver or user
    entry = JournalEntry(
        company_id=company.id, period_id=period.id, date=date,
        reference=next_reference(company, date.year, prefix="AUT" if entry_type == "auto" else "APR"),
        description=description[:300], document_ref=(document_ref or "")[:120] or None, status="posted",
        entry_type=entry_type, source_type=source_type, source_id=source_id, created_by_id=user.id,
        submitted_at=utcnow(), approved_by_id=approver.id, approved_at=utcnow(), posted_by_id=user.id,
        posted_at=utcnow(),
    )
    db.session.add(entry)
    _set_lines(entry, lines)
    db.session.flush()
    log_action("entry.auto_post", "journal_entry", entry.id,
               new={**snapshot(entry, ENTRY_FIELDS), "source": f"{source_type}:{source_id}",
                    "lines": _lines_snapshot(entry)}, user=user, company_id=company.id)
    return entry


def reverse_entry(entry, user, date, reason, allow_source=False):
    """Cria um lançamento simétrico contabilizado e marca o original como estornado."""
    if entry.status != "posted":
        raise AccountingError("Só é possível estornar lançamentos contabilizados.")
    if entry.source_type and not allow_source:
        raise AccountingError(
            f"Este lançamento foi gerado pelo módulo «{entry.source_label}». Anule a operação de origem nesse "
            "módulo para manter os registos coerentes.")
    if entry.entry_type == "reversal" or entry.reversal_of_id:
        raise AccountingError("Não é possível estornar um estorno; crie um novo lançamento.")
    if not reason or len(reason.strip()) < 10:
        raise AccountingError("Indique a justificação do estorno (mínimo 10 caracteres).")
    if date < entry.date:
        raise AccountingError("A data do estorno não pode ser anterior à do lançamento original.")
    company = db.session.get(Company, entry.company_id)
    period = require_open_period(company, date)
    reversal = JournalEntry(
        company_id=company.id, period_id=period.id, date=date,
        reference=next_reference(company, date.year, prefix="EST"),
        description=f"Estorno de {entry.reference}: {entry.description}"[:300],
        document_ref=entry.document_ref, status="posted",
        # o estorno de um apuramento anual continua fora da actividade do período
        entry_type="closing" if entry.entry_type == "closing" else "reversal",
        created_by_id=user.id, approved_by_id=user.id, approved_at=utcnow(),
        posted_by_id=user.id, posted_at=utcnow(), reversal_of_id=entry.id, reversal_reason=reason.strip()[:300],
    )
    db.session.add(reversal)
    for pos, l in enumerate(entry.lines):
        reversal.lines.append(JournalEntryLine(
            account_id=l.account_id, cost_center_id=l.cost_center_id, position=pos,
            description=l.description, debit=l.credit, credit=l.debit,
        ))
    entry.status = "reversed"
    entry.reversal_reason = reason.strip()[:300]
    db.session.flush()
    log_action("entry.reverse", "journal_entry", entry.id, old={"status": "posted"},
               new={"status": "reversed", "reversal": reversal.reference}, details=reason,
               user=user, company_id=company.id)
    return reversal


# ------------------------------------------------------------------ consultas e relatórios

def _movement_query(company_id, start=None, end=None, before=None, exclude_closing=False, cost_center_id=None):
    q = (db.session.query(JournalEntryLine.account_id,
                          func.coalesce(func.sum(JournalEntryLine.debit), 0),
                          func.coalesce(func.sum(JournalEntryLine.credit), 0))
         .join(JournalEntry, JournalEntry.id == JournalEntryLine.entry_id)
         .filter(JournalEntry.company_id == company_id, JournalEntry.status.in_(LEDGER_STATUSES)))
    if exclude_closing:
        # O apuramento anual transfere rendimentos/gastos para resultados; não é actividade do período.
        q = q.filter(JournalEntry.entry_type != "closing")
    if cost_center_id:
        q = q.filter(JournalEntryLine.cost_center_id == cost_center_id)
    if start:
        q = q.filter(JournalEntry.date >= start)
    if end:
        q = q.filter(JournalEntry.date <= end)
    if before:
        q = q.filter(JournalEntry.date < before)
    return q.group_by(JournalEntryLine.account_id)


def movements(company_id, **kw) -> dict[int, tuple[Decimal, Decimal]]:
    return {aid: (to_decimal(Decimal(str(d))), to_decimal(Decimal(str(c))))
            for aid, d, c in _movement_query(company_id, **kw).all()}


def signed_balance(account: Account, debit: Decimal, credit: Decimal) -> Decimal:
    return debit - credit if account.debit_nature else credit - debit


@dataclass
class TrialRow:
    account: Account
    opening_debit: Decimal = ZERO
    opening_credit: Decimal = ZERO
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    children: list = field(default_factory=list)

    @property
    def closing(self) -> Decimal:
        return (self.opening_debit + self.debit) - (self.opening_credit + self.credit)

    @property
    def closing_debit(self):
        return self.closing if self.closing > 0 else ZERO

    @property
    def closing_credit(self):
        return -self.closing if self.closing < 0 else ZERO

    @property
    def is_empty(self):
        return not any((self.opening_debit, self.opening_credit, self.debit, self.credit))


def trial_balance(company_id, start: dt.date, end: dt.date, hide_empty=True):
    """Balancete: saldo inicial (antes de start), movimentos do período e saldo final.
    As contas de agregação recebem a soma das subcontas."""
    accounts = Account.query.filter_by(company_id=company_id).order_by(Account.code).all()
    rows = {a.id: TrialRow(a) for a in accounts}
    for aid, (d, c) in movements(company_id, before=start).items():
        rows[aid].opening_debit, rows[aid].opening_credit = d, c
    for aid, (d, c) in movements(company_id, start=start, end=end).items():
        rows[aid].debit, rows[aid].credit = d, c
    # Agregar nos ascendentes
    for a in accounts:
        if not a.allows_posting:
            continue
        leaf = rows[a.id]
        parent = a.parent
        while parent is not None:
            p = rows[parent.id]
            p.opening_debit += leaf.opening_debit
            p.opening_credit += leaf.opening_credit
            p.debit += leaf.debit
            p.credit += leaf.credit
            parent = parent.parent
    result = [r for r in rows.values() if not (hide_empty and r.is_empty)]
    leaves = [r for r in rows.values() if r.account.allows_posting]
    totals = TrialRow(account=None)
    for r in leaves:
        totals.opening_debit += r.opening_debit
        totals.opening_credit += r.opening_credit
        totals.debit += r.debit
        totals.credit += r.credit
    return result, totals


def ledger(account: Account, start: dt.date, end: dt.date):
    """Razão de uma conta com saldo acumulado (na natureza da conta)."""
    opening = movements(account.company_id, before=start).get(account.id, (ZERO, ZERO))
    balance = signed_balance(account, *opening)
    lines = (JournalEntryLine.query.join(JournalEntry)
             .filter(JournalEntryLine.account_id == account.id, JournalEntry.company_id == account.company_id,
                     JournalEntry.status.in_(LEDGER_STATUSES), JournalEntry.date >= start, JournalEntry.date <= end)
             .order_by(JournalEntry.date, JournalEntry.id, JournalEntryLine.position).all())
    rows = []
    total_d = total_c = ZERO
    for line in lines:
        balance += signed_balance(account, line.debit, line.credit)
        total_d += line.debit
        total_c += line.credit
        rows.append((line, balance))
    return signed_balance(account, *opening), rows, total_d, total_c, balance


def financial_summary(company_id, start: dt.date, end: dt.date) -> dict:
    """Indicadores do dashboard, todos calculados a partir dos lançamentos contabilizados."""
    accounts = {a.id: a for a in Account.query.filter_by(company_id=company_id).all()}
    period = movements(company_id, start=start, end=end, exclude_closing=True)
    cumulative = movements(company_id, end=end)

    def total(source, predicate):
        s = ZERO
        for aid, (d, c) in source.items():
            a = accounts.get(aid)
            if a and predicate(a):
                s += signed_balance(a, d, c)
        return s

    revenue = total(period, lambda a: a.type == "revenue")
    expense = total(period, lambda a: a.type == "expense")
    assets = total(cumulative, lambda a: a.type == "asset")
    liabilities = total(cumulative, lambda a: a.type == "liability")
    equity_accounts = total(cumulative, lambda a: a.type == "equity")
    accumulated_result = (total(cumulative, lambda a: a.type == "revenue")
                          - total(cumulative, lambda a: a.type == "expense"))
    return {
        "revenue": revenue,
        "expense": expense,
        "net_result": revenue - expense,
        "cash": total(cumulative, lambda a: a.category in ("cash", "bank")),
        "assets": assets,
        "liabilities": liabilities,
        "equity": equity_accounts + accumulated_result,
        "receivables": total(cumulative, lambda a: a.category == "receivable"),
        "payables": total(cumulative, lambda a: a.category == "payable"),
        "balance_check": assets - liabilities - equity_accounts - accumulated_result,
    }


def monthly_series(company_id, year: int) -> dict:
    """Receitas, gastos e resultado por mês do ano indicado."""
    q = (db.session.query(extract("month", JournalEntry.date).label("m"), Account.type,
                          func.coalesce(func.sum(JournalEntryLine.debit), 0),
                          func.coalesce(func.sum(JournalEntryLine.credit), 0))
         .join(JournalEntry, JournalEntry.id == JournalEntryLine.entry_id)
         .join(Account, Account.id == JournalEntryLine.account_id)
         .filter(JournalEntry.company_id == company_id, JournalEntry.status.in_(LEDGER_STATUSES),
                 JournalEntry.entry_type != "closing",
                 extract("year", JournalEntry.date) == year, Account.type.in_(("revenue", "expense")))
         .group_by("m", Account.type))
    revenue = [ZERO] * 12
    expense = [ZERO] * 12
    for m, typ, d, c in q.all():
        d, c = to_decimal(Decimal(str(d))), to_decimal(Decimal(str(c)))
        if typ == "revenue":
            revenue[int(m) - 1] += c - d
        else:
            expense[int(m) - 1] += d - c
    return {"revenue": revenue, "expense": expense, "result": [r - e for r, e in zip(revenue, expense)]}


def expense_breakdown(company_id, start, end, limit=6):
    accounts = {a.id: a for a in Account.query.filter_by(company_id=company_id, type="expense").all()}
    totals = defaultdict(lambda: ZERO)
    for aid, (d, c) in movements(company_id, start=start, end=end, exclude_closing=True).items():
        a = accounts.get(aid)
        if a is None:
            continue
        # Agrupar pela conta de 2.º nível (ex.: 62 Fornecimentos e serviços)
        top = a
        while top.parent is not None and top.parent.parent is not None:
            top = top.parent
        totals[f"{top.code} {top.name}"] += d - c
    items = sorted(((k, v) for k, v in totals.items() if v != 0), key=lambda kv: kv[1], reverse=True)
    if len(items) > limit:
        other = sum((v for _, v in items[limit - 1:]), ZERO)
        items = items[:limit - 1] + [("Outros", other)]
    return items
