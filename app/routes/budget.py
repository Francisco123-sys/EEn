"""Fase 4: orçamento e controlo financeiro."""
from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.forms import BudgetForm
from app.models import Budget, utcnow
from app.services import budget as svc
from app.services.accounting import AccountingError
from app.services.audit_service import log_action
from app.utils import choices
from app.utils.dates import today
from app.utils.export import table_response
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("budget", __name__, url_prefix="/orcamento")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


@bp.get("/")
@permission_required("budget.view")
def index():
    budgets = scoped(Budget).order_by(Budget.year.desc(), Budget.name).all()
    summaries = {b.id: svc.execution(b)[1] for b in budgets}
    form = BudgetForm()
    form.year.data = today().year
    return render_template("budget/index.html", budgets=budgets, summaries=summaries, form=form)


@bp.post("/novo")
@permission_required("budget.manage")
def create():
    form = BudgetForm()
    if form.validate_on_submit():
        if scoped(Budget).filter_by(year=form.year.data, name=form.name.data.strip()).first():
            flash("Já existe um orçamento com esse nome nesse ano.", "danger")
            return redirect(url_for("budget.index"))
        b = Budget(company_id=g.company.id, year=form.year.data, name=form.name.data.strip(), notes=form.notes.data,
                   created_by_id=current_user.id)
        db.session.add(b)
        db.session.flush()
        log_action("budget.create", "budget", b.id, new={"year": b.year, "name": b.name})
        db.session.commit()
        return redirect(url_for("budget.detail", budget_id=b.id))
    flash("Dados inválidos.", "danger")
    return redirect(url_for("budget.index"))


@bp.route("/<int:budget_id>", methods=["GET", "POST"])
@permission_required("budget.view")
def detail(budget_id):
    b = get_scoped_or_404(Budget, budget_id)
    if request.method == "POST":
        if not current_user.can("budget.manage"):
            return redirect(url_for("budget.detail", budget_id=b.id))
        try:
            svc.save_items(b, request.form, g.company.id)
            log_action("budget.items", "budget", b.id, new={"items": len(b.items)})
            db.session.commit()
            flash("Rubricas gravadas.", "success")
        except AccountingError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("budget.detail", budget_id=b.id))
    rows, totals, elapsed = svc.execution(b)
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, f"execucao-orcamental-{b.year}", f"Execução orçamental — {b.name} {b.year}",
                              ["Conta", "Centro de custos", "Orçamento", "Pro-rata", "Realizado", "Desvio", "%",
                               "Previsão de fecho"],
                              [(f"{r['item'].account.code} {r['item'].account.name}",
                                r["item"].cost_center.code if r["item"].cost_center else "", r["budget"], r["prorata"],
                                r["actual"], r["deviation"], f"{r['pct']}%", r["forecast"]) for r in rows])
    return render_template("budget/detail.html", b=b, rows=rows, totals=totals, elapsed=elapsed,
                           accounts=choices.accounts(["expense", "revenue"]), cost_centers=choices.cost_centers())


@bp.post("/<int:budget_id>/aprovar")
@permission_required("budget.manage")
def approve(budget_id):
    b = get_scoped_or_404(Budget, budget_id)
    if b.status != "draft" or not b.items:
        flash("O orçamento tem de estar em rascunho e ter rubricas.", "danger")
    elif b.created_by_id == current_user.id:
        flash("Segregação de funções: o orçamento tem de ser aprovado por outra pessoa.", "danger")
    elif scoped(Budget).filter_by(year=b.year, status="approved").first():
        flash(f"Já existe um orçamento aprovado para {b.year}.", "danger")
    else:
        b.status, b.approved_by_id, b.approved_at = "approved", current_user.id, utcnow()
        log_action("budget.approve", "budget", b.id)
        db.session.commit()
        flash("Orçamento aprovado. Passa a ser usado no controlo de despesas.", "success")
    return redirect(url_for("budget.detail", budget_id=b.id))
