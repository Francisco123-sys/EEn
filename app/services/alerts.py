"""Geração periódica de notificações (executar diariamente: `flask run-checks`, ou pelo botão no centro)."""
import datetime as dt

from app.models import (Audit, AuditFinding, Expense, FiscalPeriod, Invoice, Irregularity, Loan, Notification, Risk,
                        TaxObligation, utcnow)
from app.services.commitments import generate_recurring
from app.services.finance import expense_has_document
from app.services.notifications import notify, users_with_permission
from app.services.stock import low_stock
from app.utils.dates import today


def _notify_once(users, company_id, title, message, link, level):
    """Evita repetir a mesma notificação não lida."""
    fresh = []
    for u in users:
        if not Notification.query.filter_by(user_id=u.id, title=title, link=link, is_read=False).first():
            fresh.append(u)
    notify(fresh, company_id, title, message, link, level)
    return len(fresh)


def generate_alerts(company):
    cid, t = company.id, today()
    sent = 0
    finance = users_with_permission(cid, "finance.manage")
    for inv in Invoice.query.filter(Invoice.company_id == cid, Invoice.doc_type.in_(("FT", "ND")),
                                    Invoice.status.in_(("issued", "partial")), Invoice.due_date < t):
        sent += _notify_once(finance, cid, f"Factura vencida {inv.number}",
                             f"{inv.client.name}: {inv.balance} em dívida há {(t - inv.due_date).days} dias.",
                             f"/financas/facturas/{inv.id}", "danger")
    for exp in Expense.query.filter(Expense.company_id == cid, Expense.status.in_(("approved", "partial")),
                                    Expense.due_date <= t + dt.timedelta(days=3)):
        sent += _notify_once(finance, cid, f"Pagamento pendente {exp.number}",
                             f"Vence em {exp.due_date:%d/%m/%Y}: {exp.balance}.", f"/financas/despesas/{exp.id}",
                             "warning")
    approvers = users_with_permission(cid, "accounting.approve")
    pending = Expense.query.filter_by(company_id=cid, status="pending").count()
    if pending:
        sent += _notify_once(approvers, cid, "Despesas por aprovar", f"{pending} despesa(s) aguardam aprovação.",
                             "/financas/despesas?status=pending", "warning")
    for loan in Loan.query.filter_by(company_id=cid):
        n = loan.next_installment
        if n and n.due_date <= t + dt.timedelta(days=5):
            sent += _notify_once(users_with_permission(cid, "treasury.manage"), cid,
                                 f"Prestação {n.number} — {loan.lender}", f"Vence em {n.due_date:%d/%m/%Y}: {n.total}.",
                                 f"/financas/emprestimos/{loan.id}", "danger" if n.due_date < t else "warning")
    stock_users = users_with_permission(cid, "stock.manage")
    for p in low_stock(cid):
        sent += _notify_once(stock_users, cid, f"Stock baixo: {p.sku}", f"{p.name}: {p.quantity_label} em stock.",
                             f"/stock/produtos/{p.id}", "warning")
    tax_users = users_with_permission(cid, "tax.manage")
    for ob in TaxObligation.query.filter(TaxObligation.company_id == cid, TaxObligation.status == "pending",
                                         TaxObligation.due_date <= t + dt.timedelta(days=7)):
        late = ob.due_date < t
        sent += _notify_once(tax_users, cid, f"{'Imposto vencido' if late else 'Prazo fiscal'}: {ob.description}",
                             f"Vencimento {ob.due_date:%d/%m/%Y} — {ob.amount}.", "/fiscal/obrigacoes",
                             "danger" if late else "warning")
    auditors = users_with_permission(cid, "audit.manage")
    for a in Audit.query.filter(Audit.company_id == cid, Audit.status == "planned",
                                Audit.start_date <= t + dt.timedelta(days=7)):
        sent += _notify_once([a.lead] + auditors, cid, f"Auditoria próxima: {a.code}",
                             f"«{a.title}» começa em {a.start_date:%d/%m/%Y}.", f"/auditoria/{a.id}", "info")
    responders = users_with_permission(cid, "audit.respond")
    for f in AuditFinding.query.join(Audit).filter(Audit.company_id == cid):
        if f.is_overdue:
            sent += _notify_once(responders + auditors, cid, f"Recomendação atrasada: {f.code}",
                                 f"«{f.title}» — prazo {f.due_date:%d/%m/%Y}.",
                                 f"/auditoria/constatacoes/{f.id}", "danger")
    missing = [e for e in Expense.query.filter(Expense.company_id == cid,
                                                Expense.status.in_(("approved", "partial", "paid")))
               if not expense_has_document(e)]
    if missing:
        sent += _notify_once(finance, cid, "Documentos em falta",
                             f"{len(missing)} despesa(s) aprovada(s) sem comprovativo anexado.",
                             "/financas/despesas?sem_documento=1", "warning")
    risk_users = users_with_permission(cid, "risks.manage")
    for r in Risk.query.filter(Risk.company_id == cid, Risk.status != "closed"):
        if r.inherent_band[0] == "critical":
            sent += _notify_once(risk_users, cid, f"Risco crítico: {r.code}", r.title, f"/riscos/{r.id}/editar",
                                 "danger")
    irr_users = users_with_permission(cid, "irregularities.manage")
    n = Irregularity.query.filter(Irregularity.company_id == cid, Irregularity.status == "open",
                                  Irregularity.risk_level.in_(("critical", "high"))).count()
    if n:
        sent += _notify_once(irr_users, cid, "Irregularidades por analisar",
                             f"{n} indício(s) de risco elevado/crítico aguardam análise.",
                             "/auditoria/irregularidades?status=open", "danger")
    # encerramento contabilístico do mês anterior
    if t.day >= 10:
        py, pm = (t.year - 1, 12) if t.month == 1 else (t.year, t.month - 1)
        p = FiscalPeriod.query.filter_by(company_id=cid, year=py, month=pm).first()
        if p is not None and not p.is_closed:
            sent += _notify_once(users_with_permission(cid, "accounting.periods"), cid,
                                 f"Encerramento de {pm:02d}/{py} pendente",
                                 "O período anterior continua aberto.", f"/contabilidade/periodos?year={py}", "info")
    return sent


def run_all_checks(company, user=None):
    generate_recurring(company)
    from app.services.irregularities import run_detection
    new, detected = run_detection(company, user)
    sent = generate_alerts(company)
    return new, detected, sent, utcnow()
