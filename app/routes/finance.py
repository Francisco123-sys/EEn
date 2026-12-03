"""Fase 3: clientes, fornecedores, facturação, despesas, receitas e pagamentos."""
import datetime as dt

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.forms import ClientForm, ExpenseForm, RevenueForm, SupplierForm
from app.models import (EXPENSE_STATUSES, INVOICE_STATUSES, INVOICE_TYPES, PAYMENT_METHODS, Approval, Client, Expense,
                        Invoice, Payment, Product, Revenue, Supplier, Tax)
from app.services import finance as fin
from app.services.accounting import AccountingError
from app.services.documents import attachments
from app.utils import choices
from app.utils.crud import Crud, register
from app.utils.dates import parse_date, today
from app.utils.export import table_response
from app.utils.money import ZERO
from app.utils.pdf import invoice_pdf, receipt_pdf
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("finance", __name__, url_prefix="/financas")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def _fail(exc, endpoint, **kw):
    db.session.rollback()
    flash(str(exc), "danger")
    return redirect(url_for(endpoint, **kw))


# ================================================================ clientes e fornecedores

register(bp, Crud(
    name="clients", model=Client, form_cls=ClientForm, title="Cliente", title_plural="Clientes", url="/clientes",
    section="Finanças", icon="users-round", view_perm="finance.view", manage_perm="finance.manage",
    search=("name", "code", "nuit", "email"), order=lambda: [Client.name], code_prefix="C",
    detail_endpoint="client_detail",
    columns=[("Código", "code"), ("Nome", "name"), ("NUIT", "nuit"), ("Telefone", "phone"),
             ("Limite de crédito", "credit_limit", "money"), ("Em dívida", fin.client_open_balance, "money"),
             ("Activo", "is_active", "bool")]))

register(bp, Crud(
    name="suppliers", model=Supplier, form_cls=SupplierForm, title="Fornecedor", title_plural="Fornecedores",
    url="/fornecedores", section="Finanças", icon="truck", view_perm="finance.view", manage_perm="finance.manage",
    search=("name", "code", "nuit", "email"), order=lambda: [Supplier.name], code_prefix="F",
    detail_endpoint="supplier_detail",
    columns=[("Código", "code"), ("Nome", "name"), ("NUIT", "nuit"), ("Telefone", "phone"), ("Email", "email"),
             ("Prazo (dias)", "payment_terms_days"), ("Activo", "is_active", "bool")]))


def _partner_detail(model, kind, obj_id):
    partner = get_scoped_or_404(model, obj_id)
    rows, balance = fin.partner_statement(partner, kind)
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, f"extracto-{partner.code}", f"Extracto de conta corrente — {partner.name}",
                              ["Data", "Documento", "Tipo", "Débito", "Crédito", "Saldo"],
                              [(r["date"].strftime("%d/%m/%Y"), r["number"], r["label"], r["debit"], r["credit"],
                                r["balance"]) for r in rows])
    return render_template("finance/partner_detail.html", partner=partner, kind=kind, rows=rows, balance=balance,
                           documents=attachments(g.company.id, kind, partner.id))


@bp.get("/clientes/<int:obj_id>")
@permission_required("finance.view")
def client_detail(obj_id):
    return _partner_detail(Client, "client", obj_id)


@bp.get("/fornecedores/<int:obj_id>")
@permission_required("finance.view")
def supplier_detail(obj_id):
    return _partner_detail(Supplier, "supplier", obj_id)


@bp.get("/antiguidade")
@permission_required("finance.view")
def aging():
    kind = "supplier" if request.args.get("tipo") == "fornecedores" else "client"
    rows, totals = fin.aging(g.company.id, kind, today())
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        header = ["Entidade"] + [b[1] for b in fin.AGING_BUCKETS] + ["Total"]
        data = [[name] + [r[b[0]] for b in fin.AGING_BUCKETS] + [r["total"]] for name, r in rows]
        data.append(["TOTAL"] + [totals[b[0]] for b in fin.AGING_BUCKETS] + [totals["total"]])
        return table_response(fmt, f"antiguidade-{kind}", "Antiguidade de saldos", header, data)
    return render_template("finance/aging.html", rows=rows, totals=totals, kind=kind, buckets=fin.AGING_BUCKETS)


# ================================================================ facturação

@bp.get("/facturas")
@permission_required("finance.view")
def invoices():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    doc_type = request.args.get("tipo", "")
    query = scoped(Invoice).join(Client)
    if q:
        query = query.filter(or_(Invoice.number.ilike(f"%{q}%"), Client.name.ilike(f"%{q}%"),
                                 Client.nuit.ilike(f"{q}%")))
    if doc_type in INVOICE_TYPES:
        query = query.filter(Invoice.doc_type == doc_type)
    if status == "overdue":
        query = query.filter(Invoice.status.in_(("issued", "partial")), Invoice.doc_type.in_(("FT", "ND")),
                             Invoice.due_date < today())
    elif status in INVOICE_STATUSES:
        query = query.filter(Invoice.status == status)
    query = query.order_by(Invoice.date.desc(), Invoice.id.desc())
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, "facturas", "Facturação",
                              ["Número", "Tipo", "Data", "Vencimento", "Cliente", "NUIT", "Total", "Em dívida", "Estado"],
                              [(i.number or "(rascunho)", i.type_label, i.date.strftime("%d/%m/%Y"),
                                i.due_date.strftime("%d/%m/%Y"), i.client.name, i.client.nuit or "", i.total, i.balance,
                                i.status_label) for i in query.all()])
    page = query.paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    open_q = scoped(Invoice).filter(Invoice.doc_type.in_(("FT", "ND")), Invoice.status.in_(("issued", "partial")))
    open_items = open_q.all()
    summary = {"open": sum((i.balance for i in open_items), ZERO),
               "overdue": sum((i.balance for i in open_items if i.is_overdue), ZERO),
               "overdue_n": sum(1 for i in open_items if i.is_overdue),
               "drafts": scoped(Invoice).filter_by(status="draft").count()}
    return render_template("finance/invoices.html", page=page, q=q, status=status, doc_type=doc_type,
                           statuses=INVOICE_STATUSES, types=INVOICE_TYPES, summary=summary)


def _invoice_ctx(invoice=None, posted=None):
    items = []
    if posted is not None:
        cols = [posted.getlist(k) for k in ("item_description", "item_quantity", "item_price", "item_discount",
                                            "item_tax", "item_account", "item_product")]
        items = [dict(zip(("description", "quantity", "price", "discount", "tax", "account", "product"), r))
                 for r in zip(*cols)]
    elif invoice is not None:
        items = [{"description": i.description, "quantity": f"{i.quantity:.3f}".rstrip("0").rstrip("."),
                  "price": f"{i.unit_price:.2f}".replace(".", ","), "discount": f"{i.discount_pct:.2f}".rstrip("0").rstrip("."),
                  "tax": str(i.tax_id or ""), "account": str(i.revenue_account_id),
                  "product": str(i.product_id or "")} for i in invoice.items]
    open_invoices = scoped(Invoice).filter(Invoice.doc_type == "FT",
                                           Invoice.status.in_(("issued", "partial", "paid"))).order_by(
        Invoice.date.desc()).limit(200).all()
    from app.services.settings import account_code
    products = scoped(Product).filter(Product.is_active.is_(True)).order_by(Product.name).all()
    return {"products": products, "invoice": invoice, "items": items, "clients": choices.clients(optional=False),
            "taxes": choices.taxes(["IVA"]), "accounts": choices.accounts(["revenue"]), "types": INVOICE_TYPES,
            "open_invoices": open_invoices, "posted": posted, "today": today(),
            "default_account": account_code(g.company.id, "sales"),
            "tax_rates": {str(t.id): str(t.rate) for t in scoped(Tax).filter(Tax.rate.isnot(None))},
            "client_terms": {c.id: c.payment_terms_days for c in scoped(Client)}}


@bp.route("/facturas/nova", methods=["GET", "POST"])
@bp.route("/facturas/<int:invoice_id>/editar", methods=["GET", "POST"])
@permission_required("finance.manage")
def invoice_form(invoice_id=None):
    invoice = get_scoped_or_404(Invoice, invoice_id) if invoice_id else None
    if invoice and invoice.status != "draft":
        flash("Só é possível editar documentos em rascunho.", "warning")
        return redirect(url_for("finance.invoice_detail", invoice_id=invoice.id))
    if request.method == "POST":
        f = request.form
        try:
            date, due = parse_date(f.get("date")), parse_date(f.get("due_date"))
            if not date or not due:
                raise AccountingError("Datas inválidas.")
            items = fin.parse_invoice_items(f)
            invoice = fin.save_invoice(g.company, current_user, invoice, f.get("client_id", type=int),
                                       f.get("doc_type", "FT"), date, due, items, f.get("notes"),
                                       f.get("related_invoice_id", type=int))
            warnings = []
            if f.get("action") == "issue":
                warnings = fin.issue_invoice(invoice, current_user)
            db.session.commit()
        except AccountingError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            ctx = _invoice_ctx(get_scoped_or_404(Invoice, invoice_id) if invoice_id else None, f)
            return render_template("finance/invoice_form.html", **ctx), 422
        for w in warnings:
            flash(w, "warning")
        flash(f"{invoice.type_label} {invoice.number or '(rascunho)'} gravada.", "success")
        return redirect(url_for("finance.invoice_detail", invoice_id=invoice.id))
    return render_template("finance/invoice_form.html", **_invoice_ctx(invoice))


@bp.get("/facturas/<int:invoice_id>")
@permission_required("finance.view")
def invoice_detail(invoice_id):
    inv = get_scoped_or_404(Invoice, invoice_id)
    credit_notes = scoped(Invoice).filter_by(related_invoice_id=inv.id).all()
    return render_template("finance/invoice_detail.html", inv=inv, credit_notes=credit_notes, today=today(),
                           banks=choices.bank_accounts(), methods=PAYMENT_METHODS,
                           documents=attachments(g.company.id, "invoice", inv.id))


@bp.get("/facturas/<int:invoice_id>/pdf")
@permission_required("finance.view")
def invoice_pdf_view(invoice_id):
    inv = get_scoped_or_404(Invoice, invoice_id)
    name = (inv.number or f"rascunho-{inv.id}").replace(" ", "_").replace("/", "-")
    return Response(invoice_pdf(inv), mimetype="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{name}.pdf"'})


@bp.post("/facturas/<int:invoice_id>/<action>")
@permission_required("finance.manage")
def invoice_action(invoice_id, action):
    inv = get_scoped_or_404(Invoice, invoice_id)
    try:
        if action == "emitir":
            for w in fin.issue_invoice(inv, current_user):
                flash(w, "warning")
            msg = f"Documento emitido: {inv.number}."
        elif action == "eliminar":
            if inv.status != "draft":
                raise AccountingError("Só rascunhos podem ser eliminados; documentos emitidos são anulados.")
            db.session.delete(inv)
            db.session.commit()
            flash("Rascunho eliminado.", "info")
            return redirect(url_for("finance.invoices"))
        elif action == "anular":
            if not current_user.can("accounting.reverse"):
                abort(403)
            fin.cancel_invoice(inv, current_user, request.form.get("reason", ""),
                               parse_date(request.form.get("date"), today()))
            msg = "Documento anulado (lançamento estornado)."
        elif action == "converter":
            new = fin.proforma_to_invoice(inv, current_user)
            db.session.commit()
            flash("Proforma convertida em factura (rascunho).", "success")
            return redirect(url_for("finance.invoice_detail", invoice_id=new.id))
        elif action == "receber":
            p = fin.register_payment(g.company, current_user, "in", parse_date(request.form.get("date"), today()),
                                     request.form.get("amount"), request.form.get("method"),
                                     request.form.get("bank_account_id", type=int), invoice_id=inv.id,
                                     reference=request.form.get("reference"))
            msg = f"Recebimento {p.number} registado."
        else:
            abort(404)
        db.session.commit()
    except (AccountingError, ValueError) as exc:
        return _fail(exc, "finance.invoice_detail", invoice_id=invoice_id)
    flash(msg, "success")
    return redirect(url_for("finance.invoice_detail", invoice_id=invoice_id))


# ================================================================ despesas

def _expense_choices(form):
    form.supplier_id.choices = choices.suppliers()
    form.expense_account_id.choices = choices.accounts(["expense", "asset"])
    form.cost_center_id.choices = choices.cost_centers()


@bp.get("/despesas")
@permission_required("finance.view")
def expenses():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    query = scoped(Expense).outerjoin(Supplier)
    if q:
        query = query.filter(or_(Expense.number.ilike(f"%{q}%"), Expense.description.ilike(f"%{q}%"),
                                 Expense.supplier_doc.ilike(f"%{q}%"), Supplier.name.ilike(f"%{q}%"),
                                 Supplier.nuit.ilike(f"{q}%")))
    if status in EXPENSE_STATUSES:
        query = query.filter(Expense.status == status)
    items = query.order_by(Expense.date.desc(), Expense.id.desc())
    if request.args.get("sem_documento"):
        ids = [e.id for e in items.all() if e.status in ("approved", "partial", "paid") and not fin.expense_has_document(e)]
        items = scoped(Expense).filter(Expense.id.in_(ids or [0])).order_by(Expense.date.desc())
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, "despesas", "Despesas",
                              ["Número", "Data", "Fornecedor", "Doc.", "Descrição", "Conta", "Total", "Por pagar", "Estado"],
                              [(e.number, e.date.strftime("%d/%m/%Y"), e.supplier.name if e.supplier else "",
                                e.supplier_doc or "", e.description, e.expense_account.code, e.total, e.balance,
                                e.status_label) for e in items.all()])
    page = items.paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    counts = dict(db.session.query(Expense.status, db.func.count()).filter(Expense.company_id == g.company.id)
                  .group_by(Expense.status).all())
    return render_template("finance/expenses.html", page=page, q=q, status=status, statuses=EXPENSE_STATUSES,
                           counts=counts)


@bp.route("/despesas/nova", methods=["GET", "POST"])
@bp.route("/despesas/<int:expense_id>/editar", methods=["GET", "POST"])
@permission_required("finance.manage")
def expense_form(expense_id=None):
    expense = get_scoped_or_404(Expense, expense_id) if expense_id else None
    if expense and expense.items:
        return redirect(url_for("stock.purchase_form", expense_id=expense.id))
    form = ExpenseForm(obj=expense)
    _expense_choices(form)
    if request.method == "GET" and expense is None:
        form.date.data = today()
        form.due_date.data = today() + dt.timedelta(days=30)
    if form.validate_on_submit():
        try:
            expense = fin.save_expense(g.company, current_user, expense, {
                "supplier_id": form.supplier_id.data, "supplier_doc": form.supplier_doc.data,
                "date": form.date.data, "due_date": form.due_date.data, "description": form.description.data,
                "expense_account_id": form.expense_account_id.data, "cost_center_id": form.cost_center_id.data,
                "net": form.net.data, "tax_amount": form.tax_amount.data})
            if request.form.get("action") == "submit":
                fin.submit_expense(expense, current_user)
            db.session.commit()
        except AccountingError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return render_template("finance/expense_form.html", form=form, expense=expense), 422
        if expense.budget_warning:
            flash("Aviso orçamental: " + expense.budget_warning, "warning")
        flash(f"Despesa {expense.number} gravada ({expense.status_label}).", "success")
        return redirect(url_for("finance.expense_detail", expense_id=expense.id))
    return render_template("finance/expense_form.html", form=form, expense=expense)


@bp.get("/despesas/<int:expense_id>")
@permission_required("finance.view")
def expense_detail(expense_id):
    e = get_scoped_or_404(Expense, expense_id)
    approvals = Approval.query.filter_by(entity_type="expense", entity_id=e.id).order_by(Approval.created_at).all()
    return render_template("finance/expense_detail.html", e=e, approvals=approvals, today=today(),
                           banks=choices.bank_accounts(), methods=PAYMENT_METHODS,
                           has_document=fin.expense_has_document(e),
                           documents=attachments(g.company.id, "expense", e.id))


@bp.post("/despesas/<int:expense_id>/<action>")
@login_required
def expense_action(expense_id, action):
    e = get_scoped_or_404(Expense, expense_id)
    perms = {"submeter": "finance.manage", "aprovar": "accounting.approve", "rejeitar": "accounting.approve",
             "pagar": "finance.manage", "eliminar": "finance.manage", "reabrir": "finance.manage"}
    if action not in perms:
        abort(404)
    if not current_user.can(perms[action]):
        abort(403)
    try:
        if action == "submeter":
            fin.submit_expense(e, current_user)
            msg = "Despesa submetida para aprovação."
        elif action == "aprovar":
            level = fin.approve_expense(e, current_user, request.form.get("comment"))
            msg = (f"Aprovação de nível {level} registada." if e.status == "pending"
                   else "Despesa aprovada e contabilizada.")
        elif action == "rejeitar":
            fin.reject_expense(e, current_user, request.form.get("reason", ""))
            msg = "Despesa rejeitada."
        elif action == "reabrir":
            if e.status != "rejected":
                raise AccountingError("Só despesas rejeitadas podem ser reabertas.")
            e.status = "draft"
            msg = "Despesa reaberta como rascunho."
        elif action == "pagar":
            p = fin.register_payment(g.company, current_user, "out", parse_date(request.form.get("date"), today()),
                                     request.form.get("amount"), request.form.get("method"),
                                     request.form.get("bank_account_id", type=int), expense_id=e.id,
                                     reference=request.form.get("reference"))
            msg = f"Pagamento {p.number} registado."
        elif action == "eliminar":
            if e.status not in ("draft", "rejected"):
                raise AccountingError("Só rascunhos ou despesas rejeitadas podem ser eliminados.")
            Approval.query.filter_by(entity_type="expense", entity_id=e.id).delete()
            db.session.delete(e)
            db.session.commit()
            flash("Despesa eliminada.", "info")
            return redirect(url_for("finance.expenses"))
        db.session.commit()
    except (AccountingError, ValueError) as exc:
        return _fail(exc, "finance.expense_detail", expense_id=expense_id)
    flash(msg, "success")
    return redirect(url_for("finance.expense_detail", expense_id=expense_id))


# ================================================================ receitas

@bp.get("/receitas")
@permission_required("finance.view")
def revenues():
    q = request.args.get("q", "").strip()
    query = scoped(Revenue)
    if q:
        query = query.filter(or_(Revenue.number.ilike(f"%{q}%"), Revenue.description.ilike(f"%{q}%")))
    query = query.order_by(Revenue.date.desc(), Revenue.id.desc())
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, "receitas", "Receitas sem factura",
                              ["Número", "Data", "Descrição", "Cliente", "Conta", "Total", "Meio"],
                              [(r.number, r.date.strftime("%d/%m/%Y"), r.description, r.client.name if r.client else "",
                                r.revenue_account.code, r.total, r.method_label) for r in query.all()])
    page = query.paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    return render_template("finance/revenues.html", page=page, q=q)


@bp.route("/receitas/nova", methods=["GET", "POST"])
@permission_required("finance.manage")
def revenue_form():
    form = RevenueForm()
    form.client_id.choices = choices.clients()
    form.revenue_account_id.choices = choices.accounts(["revenue"])
    form.bank_account_id.choices = choices.bank_accounts()
    form.cost_center_id.choices = choices.cost_centers()
    if request.method == "GET":
        form.date.data = today()
    if form.validate_on_submit():
        try:
            r = fin.register_revenue(g.company, current_user, {f.name: f.data for f in form})
            db.session.commit()
        except AccountingError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return render_template("finance/revenue_form.html", form=form), 422
        flash(f"Receita {r.number} registada e contabilizada.", "success")
        return redirect(url_for("finance.revenues"))
    return render_template("finance/revenue_form.html", form=form)


# ================================================================ pagamentos e recebimentos

@bp.get("/pagamentos")
@permission_required("finance.view")
def payments():
    q = request.args.get("q", "").strip()
    direction = request.args.get("direccao", "")
    query = scoped(Payment).outerjoin(Client, Payment.client_id == Client.id).outerjoin(
        Supplier, Payment.supplier_id == Supplier.id)
    if q:
        query = query.filter(or_(Payment.number.ilike(f"%{q}%"), Payment.reference.ilike(f"%{q}%"),
                                 Client.name.ilike(f"%{q}%"), Supplier.name.ilike(f"%{q}%")))
    if direction in ("in", "out"):
        query = query.filter(Payment.direction == direction)
    query = query.order_by(Payment.date.desc(), Payment.id.desc())
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, "pagamentos", "Recebimentos e pagamentos",
                              ["Número", "Data", "Tipo", "Entidade", "Meio", "Conta", "Valor", "Estado"],
                              [(p.number, p.date.strftime("%d/%m/%Y"), "Recebimento" if p.direction == "in" else "Pagamento",
                                p.partner.name if p.partner else "", p.method_label, p.bank_account.name, p.amount,
                                "Anulado" if p.status == "cancelled" else "Válido") for p in query.all()])
    page = query.paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
    return render_template("finance/payments.html", page=page, q=q, direction=direction)


@bp.route("/pagamentos/novo", methods=["GET", "POST"])
@permission_required("finance.manage")
def payment_form():
    direction = request.values.get("direccao", "in")
    if request.method == "POST":
        f = request.form
        try:
            p = fin.register_payment(g.company, current_user, direction, parse_date(f.get("date"), today()),
                                     f.get("amount"), f.get("method"), f.get("bank_account_id", type=int),
                                     partner_id=f.get("partner_id", type=int), reference=f.get("reference"),
                                     notes=f.get("notes"))
            db.session.commit()
        except (AccountingError, ValueError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        else:
            flash(f"{p.number} registado (adiantamento/pagamento sem documento associado).", "success")
            return redirect(url_for("finance.payment_detail", payment_id=p.id))
    partners = choices.clients(False) if direction == "in" else choices.suppliers(False)
    return render_template("finance/payment_form.html", direction=direction, partners=partners,
                           banks=choices.bank_accounts(), methods=PAYMENT_METHODS, today=today())


@bp.get("/pagamentos/<int:payment_id>")
@permission_required("finance.view")
def payment_detail(payment_id):
    p = get_scoped_or_404(Payment, payment_id)
    return render_template("finance/payment_detail.html", p=p, today=today(),
                           documents=attachments(g.company.id, "payment", p.id))


@bp.get("/pagamentos/<int:payment_id>/pdf")
@permission_required("finance.view")
def payment_pdf(payment_id):
    p = get_scoped_or_404(Payment, payment_id)
    return Response(receipt_pdf(p), mimetype="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{p.number.replace(" ", "_").replace("/", "-")}.pdf"'})


@bp.post("/pagamentos/<int:payment_id>/anular")
@permission_required("finance.manage", "accounting.reverse")
def payment_cancel(payment_id):
    p = get_scoped_or_404(Payment, payment_id)
    try:
        fin.cancel_payment(p, current_user, request.form.get("reason", ""), parse_date(request.form.get("date"), today()))
        db.session.commit()
    except AccountingError as exc:
        return _fail(exc, "finance.payment_detail", payment_id=payment_id)
    flash("Pagamento anulado (lançamento estornado).", "success")
    return redirect(url_for("finance.payment_detail", payment_id=payment_id))
