"""Fase 4: gestão fiscal (impostos configuráveis, apuramento de IVA, obrigações e calendário)."""
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.forms import ObligationForm, TaxForm
from app.models import OBLIGATION_STATUSES, BankAccount, Tax, TaxObligation
from app.services import tax as svc
from app.services.accounting import AccountingError
from app.services.audit_service import log_action, snapshot
from app.utils import choices
from app.utils.dates import parse_date, today
from app.utils.export import table_response
from app.utils.money import ZERO, to_decimal
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("tax", __name__, url_prefix="/fiscal")

TAX_FIELDS = ("code", "name", "kind", "rate", "brackets", "valid_from", "valid_to", "due_day", "account_id",
              "is_validated", "validated_by", "legal_reference", "is_active")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def parse_brackets(text):
    rows = []
    for n, line in enumerate((text or "").strip().splitlines(), start=1):
        if not line.strip():
            continue
        parts = [p.strip() for p in line.replace("\t", ";").split(";")]
        if len(parts) != 2:
            raise AccountingError(f"Escalão {n}: use «limite;taxa».")
        try:
            upper = None if parts[0] in ("-", "", "∞") else str(to_decimal(parts[0]))
            rate = Decimal(parts[1].replace(",", ".").replace("%", ""))
        except (ValueError, InvalidOperation) as exc:
            raise AccountingError(f"Escalão {n}: valores inválidos.") from exc
        if not (0 <= rate <= 100):
            raise AccountingError(f"Escalão {n}: taxa entre 0 e 100.")
        rows.append({"up_to": upper, "rate": str(rate)})
    uppers = [Decimal(r["up_to"]) for r in rows if r["up_to"]]
    if uppers != sorted(uppers) or any(r["up_to"] is None for r in rows[:-1]):
        raise AccountingError("Os escalões devem estar por ordem crescente e só o último pode não ter limite.")
    return rows or None


def brackets_text(brackets):
    return "\n".join(f"{b['up_to'] or '-'};{b['rate']}" for b in (brackets or []))


@bp.get("/")
@permission_required("tax.view")
def index():
    taxes = scoped(Tax).order_by(Tax.kind, Tax.valid_from.desc()).all()
    pending = scoped(TaxObligation).filter_by(status="pending").order_by(TaxObligation.due_date).all()
    year = request.args.get("year", type=int) or today().year
    try:
        vat = svc.vat_summary(g.company.id, year)
    except AccountingError as exc:
        vat, _ = [], flash(str(exc), "warning")
    return render_template("tax/index.html", taxes=taxes, pending=pending, vat=vat, year=year, today=today(),
                           unvalidated=[t for t in taxes if not t.is_validated and t.is_active])


@bp.route("/impostos/novo", methods=["GET", "POST"])
@bp.route("/impostos/<int:tax_id>/editar", methods=["GET", "POST"])
@permission_required("tax.manage")
def tax_form(tax_id=None):
    tax = get_scoped_or_404(Tax, tax_id) if tax_id else None
    form = TaxForm(obj=tax)
    form.account_id.choices = choices.accounts(["liability", "asset"], optional=True)
    if request.method == "GET" and tax:
        form.brackets.data = brackets_text(tax.brackets)
    if form.validate_on_submit():
        try:
            brackets = parse_brackets(form.brackets.data)
            if form.rate.data is None and not brackets:
                raise AccountingError("Indique a taxa ou os escalões.")
            if form.valid_to.data and form.valid_to.data < form.valid_from.data:
                raise AccountingError("O fim da vigência é anterior ao início.")
            if form.is_validated.data and not (form.validated_by.data or "").strip():
                raise AccountingError("Indique quem validou a taxa.")
            clash = scoped(Tax).filter(Tax.code == form.code.data.strip(), Tax.valid_from == form.valid_from.data)
            if tax:
                clash = clash.filter(Tax.id != tax.id)
            if clash.first():
                raise AccountingError("Já existe este código com a mesma data de início de vigência.")
        except AccountingError as exc:
            flash(str(exc), "danger")
            return render_template("tax/tax_form.html", form=form, tax=tax), 422
        old = snapshot(tax, TAX_FIELDS) if tax else None
        if tax is None:
            tax = Tax(company_id=g.company.id)
            db.session.add(tax)
        form.populate_obj(tax)
        tax.code = tax.code.strip()
        tax.brackets = brackets
        db.session.flush()
        log_action("tax.update" if old else "tax.create", "tax", tax.id, old=old, new=snapshot(tax, TAX_FIELDS))
        db.session.commit()
        flash("Imposto gravado.", "success")
        return redirect(url_for("tax.index"))
    return render_template("tax/tax_form.html", form=form, tax=tax)


@bp.post("/impostos/referencia")
@permission_required("tax.manage")
def install_reference():
    n = svc.install_reference_taxes(g.company)
    db.session.commit()
    flash(f"{n} imposto(s) de referência criado(s) como NÃO VALIDADOS. Confirme taxas, escalões e prazos com um "
          "profissional antes de os usar.", "warning")
    return redirect(url_for("tax.index"))


@bp.post("/iva/apurar")
@permission_required("tax.manage")
def vat_settle():
    year, month = request.form.get("year", type=int), request.form.get("month", type=int)
    if not year or not month or not 1 <= month <= 12:
        abort(400)
    try:
        entry, obligation, validated = svc.settle_vat(g.company, current_user, year, month)
        db.session.commit()
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash(f"IVA {month:02d}/{year} apurado ({entry.reference})."
              + (f" Obrigação de {obligation.amount} criada." if obligation else " Saldo a favor da empresa."),
              "success")
        if not validated:
            flash("A taxa de IVA usada ainda não está validada por um profissional.", "warning")
    return redirect(url_for("tax.index", year=year))


@bp.get("/obrigacoes")
@permission_required("tax.view")
def obligations():
    status = request.args.get("status", "")
    query = scoped(TaxObligation)
    if status == "overdue":
        query = query.filter(TaxObligation.status == "pending", TaxObligation.due_date < today())
    elif status in OBLIGATION_STATUSES:
        query = query.filter(TaxObligation.status == status)
    items = query.order_by(TaxObligation.due_date.desc()).all()
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, "obrigacoes-fiscais", "Obrigações fiscais",
                              ["Descrição", "Imposto", "Período", "Vencimento", "Valor", "Estado", "Pago em"],
                              [(o.description, o.tax.name, f"{o.period_month or '':>2}/{o.period_year}",
                                o.due_date.strftime("%d/%m/%Y"), o.amount, o.status_label,
                                o.paid_at.strftime("%d/%m/%Y") if o.paid_at else "") for o in items])
    calendar = {}
    for o in sorted(items, key=lambda o: o.due_date):
        calendar.setdefault(o.due_date.strftime("%Y-%m"), []).append(o)
    form = ObligationForm()
    form.tax_id.choices = choices.taxes()
    form.period_year.data = today().year
    return render_template("tax/obligations.html", items=items, status=status, statuses=OBLIGATION_STATUSES,
                           calendar=calendar, banks=choices.bank_accounts(), today=today(), form=form)


@bp.post("/obrigacoes/nova")
@permission_required("tax.manage")
def obligation_new():
    form = ObligationForm()
    form.tax_id.choices = choices.taxes()
    if form.validate_on_submit():
        tax = get_scoped_or_404(Tax, form.tax_id.data)
        if form.amount.data is None or form.amount.data <= 0:
            flash("Valor inválido.", "danger")
        else:
            o = TaxObligation(company_id=g.company.id, tax_id=tax.id, description=form.description.data.strip(),
                              period_year=form.period_year.data, period_month=form.period_month.data,
                              due_date=form.due_date.data, amount=form.amount.data, source_type="manual",
                              created_by_id=current_user.id)
            db.session.add(o)
            db.session.flush()
            log_action("tax.obligation_create", "tax_obligation", o.id, new={"amount": o.amount})
            db.session.commit()
            flash("Obrigação registada.", "success")
    else:
        flash("Dados inválidos: " + "; ".join(f"{k}: {', '.join(v)}" for k, v in form.errors.items()), "danger")
    return redirect(url_for("tax.obligations"))


@bp.post("/obrigacoes/<int:ob_id>/pagar")
@permission_required("tax.manage")
def obligation_pay(ob_id):
    ob = get_scoped_or_404(TaxObligation, ob_id)
    try:
        bank = get_scoped_or_404(BankAccount, request.form.get("bank_account_id", type=int))
        entry = svc.pay_obligation(ob, current_user, bank, parse_date(request.form.get("date"), today()),
                                   request.form.get("reference"))
        db.session.commit()
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash(f"Pagamento registado ({entry.reference}).", "success")
    return redirect(url_for("tax.obligations"))
