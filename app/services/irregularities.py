"""Motor de regras de detecção de possíveis irregularidades.

Cada resultado é um INDÍCIO que exige investigação humana — nunca uma prova de fraude.
As regras são idempotentes: a impressão digital (fingerprint) evita alertas repetidos.
"""
import datetime as dt
import statistics
from collections import defaultdict
from decimal import Decimal

from app.extensions import db
from app.models import (AuditLog, BankReconciliation, BankTransaction, CashClosing, Document, Expense, Irregularity,
                        JournalEntry, JournalEntryLine, Payment, Role, TaxObligation, User)
from app.services import accounting as acc
from app.services.audit_service import log_action
from app.utils.dates import today
from app.utils.money import ZERO

RULES = {
    "R01": ("Facturas de fornecedor potencialmente duplicadas", "high"),
    "R02": ("Pagamentos potencialmente duplicados", "high"),
    "R03": ("Despesas sem comprovativo", "moderate"),
    "R04": ("Lançamentos desequilibrados", "critical"),
    "R05": ("Movimentos bancários não reconciliados há mais de 30 dias", "moderate"),
    "R06": ("Despesas superiores ao orçamento", "moderate"),
    "R07": ("Pagamentos sem despesa aprovada associada", "high"),
    "R08": ("Alterações em períodos encerrados", "high"),
    "R09": ("Impostos vencidos e não pagos", "high"),
    "R10": ("Diferenças de saldos (reconciliação / caixa)", "high"),
    "R11": ("Valores atípicos", "low"),
    "R12": ("Lançamentos manuais em contas de terceiros", "moderate"),
    "R13": ("Lançamentos sem documento comprovativo", "low"),
    "R14": ("Possíveis conflitos de segregação de funções", "high"),
}


def _f(rule, key, title, description, entity_type=None, entity_id=None, link=None, evidence=None, risk=None):
    return {"rule": rule, "fingerprint": f"{rule}:{key}", "title": title, "description": description,
            "entity_type": entity_type, "entity_id": entity_id, "link": link, "evidence": evidence or {},
            "risk_level": risk or RULES[rule][1]}


def r01(cid):
    out = []
    groups = defaultdict(list)
    for e in Expense.query.filter(Expense.company_id == cid, Expense.status != "rejected",
                                  Expense.supplier_id.isnot(None)).all():
        if e.supplier_doc:
            groups[("doc", e.supplier_id, e.supplier_doc.strip().upper())].append(e)
        groups[("amt", e.supplier_id, e.total, e.date)].append(e)
    for key, items in groups.items():
        if len(items) > 1:
            ids = sorted(i.id for i in items)
            why = (f"documento n.º {items[0].supplier_doc}" if key[0] == "doc"
                   else f"mesmo valor ({items[0].total}) e data ({items[0].date:%d/%m/%Y})")
            out.append(_f("R01", "-".join(map(str, ids)),
                          f"Possível factura duplicada — {items[0].supplier.name}",
                          f"{len(items)} despesas do mesmo fornecedor com {why}: "
                          + ", ".join(i.number for i in items) + ".",
                          "expense", ids[-1], f"/financas/despesas/{ids[-1]}",
                          {"despesas": [i.number for i in items]}))
    return out


def r02(cid):
    out = []
    pays = Payment.query.filter_by(company_id=cid, status="valid").order_by(Payment.date).all()
    seen = set()
    for i, p in enumerate(pays):
        for q in pays[i + 1:]:
            if (q.date - p.date).days > 3:
                break
            if (q.direction == p.direction and q.amount == p.amount and q.client_id == p.client_id
                    and q.supplier_id == p.supplier_id and (q.id, p.id) not in seen):
                seen.add((q.id, p.id))
                out.append(_f("R02", f"{p.id}-{q.id}", f"Possível pagamento duplicado — {p.partner.name}",
                              f"{p.number} e {q.number}: mesmo valor ({p.amount}), mesma entidade, "
                              f"com {(q.date - p.date).days} dia(s) de diferença.",
                              "payment", q.id, f"/financas/pagamentos/{q.id}",
                              {"pagamentos": [p.number, q.number], "valor": str(p.amount)}))
    return out


def r03(cid):
    out = []
    with_docs = {d.entity_id for d in Document.query.filter_by(company_id=cid, entity_type="expense").all()}
    for e in Expense.query.filter(Expense.company_id == cid, Expense.status.in_(("approved", "partial", "paid"))):
        if e.id not in with_docs:
            out.append(_f("R03", e.id, f"Despesa sem comprovativo — {e.number}",
                          f"A despesa «{e.description}» ({e.total}) foi aprovada sem documento anexado.",
                          "expense", e.id, f"/financas/despesas/{e.id}"))
    return out


def r04(cid):
    out = []
    for e in JournalEntry.query.filter(JournalEntry.company_id == cid, JournalEntry.status.in_(acc.LEDGER_STATUSES)):
        if e.total_debit != e.total_credit:
            out.append(_f("R04", e.id, f"Lançamento desequilibrado — {e.reference}",
                          f"Débitos {e.total_debit} ≠ créditos {e.total_credit}.", "journal_entry", e.id,
                          f"/contabilidade/lancamentos/{e.id}"))
    return out


def r05(cid):
    limit = today() - dt.timedelta(days=30)
    return [_f("R05", t.id, f"Movimento bancário por reconciliar — {t.bank_account.name}",
               f"{t.date:%d/%m/%Y} «{t.description}» ({t.amount}) sem correspondência contabilística há mais de 30 dias.",
               "bank_transaction", t.id, f"/tesouraria/contas/{t.bank_account_id}/reconciliacao")
            for t in BankTransaction.query.filter(BankTransaction.company_id == cid,
                                                  BankTransaction.matched_line_id.is_(None),
                                                  BankTransaction.date < limit)]


def r06(cid):
    from app.services.budget import approved_budget, execution
    budget = approved_budget(cid, today().year)
    if budget is None:
        return []
    rows, _, _ = execution(budget)
    return [_f("R06", f"{budget.id}-{r['item'].id}-{today().year}",
               f"Orçamento excedido — {r['item'].account.code} {r['item'].account.name}",
               f"Realizado {r['actual']} acima da dotação anual {r['budget']} ({r['pct']}%).", "budget", budget.id,
               f"/orcamento/{budget.id}", risk="high" if r["pct"] >= 120 else "moderate")
            for r in rows if r["kind"] == "expense" and r["alert"] == "over"]


def r07(cid):
    return [_f("R07", p.id, f"Pagamento sem despesa aprovada — {p.number}",
               f"Pagamento de {p.amount} a {p.supplier.name if p.supplier else '—'} sem despesa aprovada associada "
               "(adiantamento ou pagamento fora do circuito de aprovação).",
               "payment", p.id, f"/financas/pagamentos/{p.id}")
            for p in Payment.query.filter(Payment.company_id == cid, Payment.direction == "out",
                                          Payment.status == "valid", Payment.expense_id.is_(None))]


def r08(cid):
    return [_f("R08", log.id, "Período encerrado reaberto",
               f"{log.user_email} reabriu o período {(log.new_values or {}).get('period', '')} em "
               f"{log.created_at:%d/%m/%Y}. Justificação: «{log.details}».", "audit_log", log.id,
               "/administracao/registo?action=period.reopen")
            for log in AuditLog.query.filter(AuditLog.company_id == cid,
                                             AuditLog.action.in_(("period.reopen", "year.reopen")))]


def r09(cid):
    return [_f("R09", o.id, f"Imposto vencido — {o.description}",
               f"Venceu em {o.due_date:%d/%m/%Y} e continua por pagar ({o.amount}).", "tax_obligation", o.id,
               "/fiscal/obrigacoes", risk="critical" if (today() - o.due_date).days > 60 else "high")
            for o in TaxObligation.query.filter(TaxObligation.company_id == cid, TaxObligation.status == "pending",
                                                TaxObligation.due_date < today())]


def r10(cid):
    out = [_f("R10", f"rec{r.id}", f"Diferença na reconciliação — {r.bank_account.name}",
              f"Reconciliação de {r.date:%d/%m/%Y} com diferença de {r.difference}.", "bank_reconciliation", r.id,
              f"/tesouraria/contas/{r.bank_account_id}/reconciliacao")
           for r in BankReconciliation.query.filter(BankReconciliation.company_id == cid,
                                                    BankReconciliation.difference != 0)]
    out += [_f("R10", f"cash{c.id}", f"Diferença no fecho de caixa — {c.bank_account.name}",
               f"Fecho de {c.date:%d/%m/%Y}: contado {c.counted}, contabilístico {c.book_balance} "
               f"(diferença {c.difference}).", "cash_closing", c.id, "/tesouraria/")
            for c in CashClosing.query.filter(CashClosing.company_id == cid, CashClosing.difference != 0)]
    return out


def r11(cid):
    out = []
    by_account = defaultdict(list)
    for line in (JournalEntryLine.query.join(JournalEntry)
                 .filter(JournalEntry.company_id == cid, JournalEntry.status == "posted",
                         JournalEntry.entry_type.in_(("normal", "auto")))):
        by_account[line.account_id].append(line)
    for lines in by_account.values():
        if len(lines) < 10:
            continue
        values = [l.debit + l.credit for l in lines]
        mean, sd = statistics.mean(values), statistics.pstdev(values)
        if sd == 0:
            continue
        for l in lines:
            v = l.debit + l.credit
            if v > mean + 3 * sd:
                out.append(_f("R11", l.id, f"Valor atípico — conta {l.account.code}",
                              f"{l.entry.reference}: {v} é superior à média ({mean:.2f}) + 3 desvios-padrão ({sd:.2f}).",
                              "journal_entry", l.entry_id, f"/contabilidade/lancamentos/{l.entry_id}",
                              {"valor": str(v), "media": f"{mean:.2f}", "desvio": f"{sd:.2f}"}))
    return out


def r12(cid):
    from app.services.settings import account_code
    codes = {account_code(cid, "receivable"), account_code(cid, "payable")}
    out = []
    for e in (JournalEntry.query.join(JournalEntryLine).join(JournalEntryLine.account)
              .filter(JournalEntry.company_id == cid, JournalEntry.status == "posted",
                      JournalEntry.entry_type == "normal", JournalEntry.source_type.is_(None))
              .distinct()):
        hit = [l.account.code for l in e.lines if l.account.code in codes]
        if hit:
            out.append(_f("R12", e.id, f"Movimento manual em conta de terceiros — {e.reference}",
                          f"Lançamento manual na(s) conta(s) {', '.join(sorted(set(hit)))}, fora dos módulos de "
                          "facturação/pagamentos (procedimento configurado).", "journal_entry", e.id,
                          f"/contabilidade/lancamentos/{e.id}"))
    return out


def r13(cid):
    return [_f("R13", e.id, f"Lançamento sem documento — {e.reference}",
               f"«{e.description}» contabilizado sem referência a documento comprovativo.", "journal_entry", e.id,
               f"/contabilidade/lancamentos/{e.id}")
            for e in JournalEntry.query.filter(JournalEntry.company_id == cid, JournalEntry.status == "posted",
                                               JournalEntry.entry_type == "normal",
                                               (JournalEntry.document_ref.is_(None)) | (JournalEntry.document_ref == ""))]


def r14(cid):
    out = [_f("R14", f"entry{e.id}", f"Mesmo utilizador criou e aprovou — {e.reference}",
              "O lançamento foi criado e aprovado pela mesma pessoa.", "journal_entry", e.id,
              f"/contabilidade/lancamentos/{e.id}")
           for e in JournalEntry.query.filter(JournalEntry.company_id == cid, JournalEntry.status == "posted",
                                              JournalEntry.entry_type == "normal",
                                              JournalEntry.created_by_id == JournalEntry.approved_by_id)]
    for u in User.query.filter(User.company_id == cid, User.is_active_flag.is_(True)):
        perms = u.permission_codes
        if {"accounting.create", "accounting.approve"} <= perms or {"finance.manage", "accounting.approve"} <= perms:
            out.append(_f("R14", f"user{u.id}", f"Perfil com funções incompatíveis — {u.name}",
                          "O utilizador pode registar e aprovar operações (as regras impedem a auto-aprovação, "
                          "mas a combinação de perfis deve ser revista).", "user", u.id,
                          f"/administracao/utilizadores/{u.id}/editar", risk="moderate"))
    return out


RULE_FUNCS = [r01, r02, r03, r04, r05, r06, r07, r08, r09, r10, r11, r12, r13, r14]


def run_detection(company, user=None):
    """Executa todas as regras e grava os novos indícios. Devolve (novos, total detectado)."""
    found = []
    for fn in RULE_FUNCS:
        found.extend(fn(company.id))
    existing = {i.fingerprint for i in Irregularity.query.filter_by(company_id=company.id)}
    count = Irregularity.query.filter_by(company_id=company.id).count()
    new = 0
    for f in found:
        if f["fingerprint"] in existing:
            continue
        existing.add(f["fingerprint"])
        count += 1
        new += 1
        db.session.add(Irregularity(company_id=company.id, code=f"IRR-{count:05d}", **f))
    db.session.flush()
    log_action("irregularities.run", "company", company.id, new={"new": new, "detected": len(found)}, user=user,
               company_id=company.id)
    return new, len(found)
