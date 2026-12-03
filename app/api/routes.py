"""API REST interna (JSON), autenticada pela sessão e protegida por CSRF nos POST."""
import calendar
import datetime as dt
from collections import Counter

from flask import Blueprint, abort, g, jsonify, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.models import (Account, Audit, AuditFinding, BankAccount, Client, Company, Document, Employee, Expense,
                        Invoice, Irregularity, JournalEntry, JournalEntryLine, Notification, Payment, Product, Risk, Supplier,
                        TaxObligation, User)
from app.services import accounting as svc
from app.utils.dates import MONTHS_PT, date_range, today
from app.utils.money import ZERO, format_money
from app.utils.security import company_required, permission_required, scoped

bp = Blueprint("api", __name__, url_prefix="/api")


def _d(value):
    """Decimal -> string (o cliente formata; nunca se converte para float no servidor)."""
    return None if value is None else str(value)


@bp.before_request
@login_required
def _guard():
    pass


def _cash_flow_monthly(cid, year, last_month):
    cash_ids = [a.id for a in Account.query.filter(Account.company_id == cid, Account.category.in_(("cash", "bank")))]
    inflow, outflow = [ZERO] * 12, [ZERO] * 12
    if cash_ids:
        rows = (db.session.query(svc.extract("month", JournalEntry.date), JournalEntry.id,
                                 db.func.sum(JournalEntryLine.debit), db.func.sum(JournalEntryLine.credit))
                .join(JournalEntry, JournalEntry.id == JournalEntryLine.entry_id)
                .filter(JournalEntry.company_id == cid, JournalEntry.status.in_(svc.LEDGER_STATUSES),
                        svc.extract("year", JournalEntry.date) == year, JournalEntryLine.account_id.in_(cash_ids))
                .group_by(svc.extract("month", JournalEntry.date), JournalEntry.id).all())
        # agrupado por lançamento para ignorar transferências internas (entrada = saída no mesmo lançamento)
        for m, _, d, c in rows:
            net = svc.to_decimal(d or 0) - svc.to_decimal(c or 0)
            if net > 0:
                inflow[int(m) - 1] += net
            elif net < 0:
                outflow[int(m) - 1] += -net
    return [_d(v) if i < last_month else None for i, v in enumerate(inflow)], \
        [_d(v) if i < last_month else None for i, v in enumerate(outflow)]


def _patrimony(cid, year, last_month):
    out = {"assets": [], "liabilities": [], "equity": []}
    for m in range(1, 13):
        if m > last_month:
            for k in out:
                out[k].append(None)
            continue
        end = dt.date(year, m, calendar.monthrange(year, m)[1])
        s = svc.financial_summary(cid, dt.date(year, m, 1), end)
        out["assets"].append(_d(s["assets"]))
        out["liabilities"].append(_d(s["liabilities"]))
        out["equity"].append(_d(s["equity"]))
    return out


@bp.get("/dashboard")
@company_required
@permission_required("dashboard.view")
def dashboard():
    start, end = date_range(request.args, g.company)
    cid, cur = g.company.id, g.company.currency
    t = today()
    summary = svc.financial_summary(cid, start, end)
    series = svc.monthly_series(cid, end.year)
    last_month = 12 if end.year < t.year else (t.month if end.year == t.year else 0)
    status_counts = dict(db.session.query(JournalEntry.status, db.func.count())
                         .filter(JournalEntry.company_id == cid).group_by(JournalEntry.status).all())
    money = lambda v: {"value": _d(v), "formatted": format_money(v, cur)}  # noqa: E731
    payload = {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "currency": cur,
        "kpis": {k: money(v) for k, v in summary.items()},
        "monthly": {"labels": MONTHS_PT, "year": end.year,
                    **{k: [_d(x) if i < last_month else None for i, x in enumerate(v)] for k, v in series.items()}},
        "expenses": [{"label": k, "value": _d(v)} for k, v in svc.expense_breakdown(cid, start, end)],
        "entries": status_counts,
        "counters": {},
    }
    c = payload["counters"]
    if current_user.can("finance.view"):
        open_inv = scoped(Invoice).filter(Invoice.doc_type.in_(("FT", "ND")), Invoice.status.in_(("issued", "partial"))).all()
        overdue = [i for i in open_inv if i.is_overdue]
        c["overdue_invoices"] = {"count": len(overdue), **money(sum((i.balance for i in overdue), ZERO))}
        c["pending_expenses"] = scoped(Expense).filter_by(status="pending").count()
        inflow, outflow = _cash_flow_monthly(cid, end.year, last_month)
        payload["cash_flow"] = {"in": inflow, "out": outflow}
    if current_user.can("tax.view"):
        pend = scoped(TaxObligation).filter_by(status="pending").all()
        c["tax_pending"] = {"count": len(pend), "overdue": sum(1 for o in pend if o.due_date < t),
                            **money(sum((o.amount for o in pend), ZERO))}
    if current_user.can("audit.view"):
        audits = scoped(Audit).all()
        c["audits_running"] = sum(1 for a in audits if a.status in ("in_progress", "reporting"))
        payload["audit_status"] = [{"label": lbl, "count": sum(1 for a in audits if a.status == k)}
                                   for k, lbl in (("planned", "Planeadas"), ("in_progress", "Em curso"),
                                                  ("reporting", "Em relato"), ("closed", "Concluídas"))]
        findings = AuditFinding.query.join(Audit).filter(Audit.company_id == cid).all()
        c["recommendations_pending"] = sum(1 for f in findings if f.status not in ("implemented", "verifying", "closed"))
        c["recommendations_overdue"] = sum(1 for f in findings if f.is_overdue)
        by_month = Counter((f.created_at.year, f.created_at.month) for f in findings)
        closed = Counter((f.verified_at.year, f.verified_at.month) for f in findings if f.verified_at)
        payload["findings_trend"] = {"opened": [by_month.get((end.year, m), 0) for m in range(1, 13)],
                                     "closed": [closed.get((end.year, m), 0) for m in range(1, 13)]}
    if current_user.can("irregularities.view"):
        irr = scoped(Irregularity).filter(Irregularity.status.in_(("open", "analysis", "confirmed"))).all()
        c["irregularities"] = {"count": len(irr), "critical": sum(1 for i in irr if i.risk_level in ("critical", "high"))}
    if current_user.can("risks.view"):
        risks = scoped(Risk).filter(Risk.status != "closed").all()
        bands = Counter(r.inherent_band[1] for r in risks)
        payload["risks"] = [{"label": b, "count": bands.get(b, 0)} for b in ("Baixo", "Moderado", "Elevado", "Crítico")]
        c["critical_risks"] = bands.get("Crítico", 0)
    if current_user.can("budget.view"):
        from app.services.budget import approved_budget, execution
        b = approved_budget(cid, end.year)
        if b:
            rows, totals, _ = execution(b, min(end, t))
            top = sorted((r for r in rows if r["kind"] == "expense"), key=lambda r: r["budget"], reverse=True)[:8]
            payload["budget"] = {"labels": [r["item"].account.name[:22] for r in top],
                                 "budget": [_d(r["budget"]) for r in top], "prorata": [_d(r["prorata"]) for r in top],
                                 "actual": [_d(r["actual"]) for r in top],
                                 "pct": int(totals["expense"]["actual"] * 100 / totals["expense"]["budget"])
                                 if totals["expense"]["budget"] else None}
    payload["patrimony"] = _patrimony(cid, end.year, last_month)
    return jsonify(payload)


@bp.get("/pesquisa")
def search():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify(results=[])
    results = []
    like = f"%{q}%"
    company = g.get("company")
    if company and current_user.can("accounting.view"):
        for a in scoped(Account).filter(or_(Account.code.ilike(f"{q}%"), Account.name.ilike(like))).limit(4):
            results.append({"type": "Conta", "title": f"{a.code} — {a.name}",
                            "url": url_for("accounting.ledger", account=a.id) if a.allows_posting
                            else url_for("accounting.accounts", q=a.code)})
        for e in (scoped(JournalEntry).filter(or_(JournalEntry.reference.ilike(like), JournalEntry.description.ilike(like),
                                                  JournalEntry.document_ref.ilike(like)))
                  .order_by(JournalEntry.date.desc()).limit(4)):
            results.append({"type": "Lançamento", "title": f"{e.reference} — {e.description}",
                            "url": url_for("accounting.entry_detail", entry_id=e.id)})
    if company and current_user.can("finance.view"):
        for c in scoped(Client).filter(or_(Client.name.ilike(like), Client.nuit.ilike(f"{q}%"), Client.code.ilike(like))).limit(4):
            results.append({"type": "Cliente", "title": f"{c.name} · NUIT {c.nuit or '—'}",
                            "url": url_for("finance.client_detail", obj_id=c.id)})
        for s in scoped(Supplier).filter(or_(Supplier.name.ilike(like), Supplier.nuit.ilike(f"{q}%"), Supplier.code.ilike(like))).limit(4):
            results.append({"type": "Fornecedor", "title": f"{s.name} · NUIT {s.nuit or '—'}",
                            "url": url_for("finance.supplier_detail", obj_id=s.id)})
        for i in scoped(Invoice).filter(Invoice.number.ilike(like)).limit(4):
            results.append({"type": "Factura", "title": f"{i.number} — {i.client.name}",
                            "url": url_for("finance.invoice_detail", invoice_id=i.id)})
        for p in scoped(Payment).filter(or_(Payment.number.ilike(like), Payment.reference.ilike(like))).limit(3):
            results.append({"type": "Transacção", "title": f"{p.number} — {p.amount}",
                            "url": url_for("finance.payment_detail", payment_id=p.id)})
        for e in scoped(Expense).filter(or_(Expense.number.ilike(like), Expense.supplier_doc.ilike(like))).limit(3):
            results.append({"type": "Despesa", "title": f"{e.number} — {e.description}",
                            "url": url_for("finance.expense_detail", expense_id=e.id)})
    if company and current_user.can("stock.view"):
        for p in scoped(Product).filter(or_(Product.name.ilike(like), Product.sku.ilike(like), Product.barcode == q)).limit(4):
            results.append({"type": "Produto", "title": f"{p.sku} — {p.name} ({p.quantity_label})",
                            "url": url_for("stock.product_detail", obj_id=p.id)})
    if company and current_user.can("payroll.view"):
        for e in scoped(Employee).filter(or_(Employee.name.ilike(like), Employee.code.ilike(like), Employee.nuit.ilike(f"{q}%"))).limit(3):
            results.append({"type": "Colaborador", "title": f"{e.name} ({e.position})",
                            "url": url_for("payroll.employee_detail", obj_id=e.id)})
    if company and current_user.can("audit.view"):
        for a in scoped(Audit).filter(or_(Audit.code.ilike(like), Audit.title.ilike(like))).limit(3):
            results.append({"type": "Auditoria", "title": f"{a.code} — {a.title}",
                            "url": url_for("audit.detail", audit_id=a.id)})
    if company and current_user.can("documents.view"):
        for d in scoped(Document).filter(Document.is_latest.is_(True), or_(Document.title.ilike(like), Document.filename.ilike(like))).limit(3):
            results.append({"type": "Documento", "title": d.title, "url": url_for("documents.detail", doc_id=d.id)})
    if company and current_user.can("treasury.view"):
        for b in scoped(BankAccount).filter(or_(BankAccount.name.ilike(like), BankAccount.number.ilike(like))).limit(2):
            results.append({"type": "Tesouraria", "title": b.name, "url": url_for("treasury.account_detail", obj_id=b.id)})
    if company and current_user.can("risks.view"):
        for r in scoped(Risk).filter(or_(Risk.code.ilike(like), Risk.title.ilike(like))).limit(3):
            results.append({"type": "Risco", "title": f"{r.code} — {r.title}", "url": url_for("risks.form", risk_id=r.id)
                            if current_user.can("risks.manage") else url_for("risks.index", q=r.code)})
    if current_user.can("admin.companies"):
        for c in Company.query.filter(or_(Company.name.ilike(like), Company.nuit.ilike(f"{q}%"))).limit(3):
            results.append({"type": "Empresa", "title": f"{c.name} (NUIT {c.nuit})",
                            "url": url_for("admin.company_form", company_id=c.id)})
    if current_user.can("admin.users"):
        uq = User.query.filter(or_(User.name.ilike(like), User.email.ilike(like)))
        if not current_user.is_superadmin:
            uq = uq.filter(User.company_id == g.company.id)
        for u in uq.limit(3):
            results.append({"type": "Utilizador", "title": f"{u.name} ({u.email})",
                            "url": url_for("admin.user_form", user_id=u.id)})
    return jsonify(results=results)


@bp.get("/notificacoes")
def notifications():
    items = (Notification.query.filter_by(user_id=current_user.id)
             .order_by(Notification.is_read, Notification.created_at.desc()).limit(20).all())
    return jsonify(items=[{"id": n.id, "title": n.title, "message": n.message, "link": n.link, "level": n.level,
                           "read": n.is_read, "date": n.created_at.strftime("%d/%m/%Y %H:%M")} for n in items])


@bp.post("/notificacoes/<int:nid>/lida")
def notification_read(nid):
    n = db.session.get(Notification, nid)
    if n is None or n.user_id != current_user.id:
        abort(404)
    n.is_read = True
    db.session.commit()
    return jsonify(ok=True)
