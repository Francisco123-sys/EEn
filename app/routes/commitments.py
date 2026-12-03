"""Páginas das despesas recorrentes, adiantamentos, empréstimos, devoluções e cópia de segurança."""
from flask import Blueprint, Response, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Employee, Expense, Loan, RecurringExpense, SalaryAdvance
from app.services import commitments as svc
from app.services.accounting import AccountingError
from app.services.audit_service import log_action
from app.services.backup import export_company
from app.utils import choices
from app.utils.dates import parse_date, today
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("commitments", __name__)


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def _run(action, success):
    """Executa uma operação numa transacção e mostra o resultado."""
    try:
        result = action()
        db.session.commit()
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return False
    flash(success(result), "success")
    return True


# ---------------------------------------------------------------- recorrentes

@bp.route("/financas/recorrentes", methods=["GET", "POST"])
@permission_required("finance.view")
def recurring():
    if request.method == "POST":
        if not current_user.can("finance.manage"):
            return render_template("errors/error.html", code=403, title="Acesso negado", message=""), 403
        f = request.form
        _run(lambda: svc.create_recurring(g.company, current_user, {
            "description": f.get("description"), "supplier_id": f.get("supplier_id", type=int),
            "expense_account_id": f.get("expense_account_id", type=int), "net": f.get("net"),
            "tax_amount": f.get("tax_amount"), "start": parse_date(f.get("start")),
            "due_days": f.get("due_days", 0, type=int)}), lambda _: "Despesa recorrente criada.")
        return redirect(url_for("commitments.recurring"))
    items = scoped(RecurringExpense).order_by(RecurringExpense.next_date).all()
    return render_template("commitments/recurring.html", items=items, today=today(), suppliers=choices.suppliers(),
                           accounts=choices.accounts(["expense"]))


@bp.post("/financas/recorrentes/gerar")
@permission_required("finance.manage")
def recurring_generate():
    _run(lambda: svc.generate_recurring(g.company),
         lambda n: f"{n} despesa(s) criada(s) em rascunho." if n else "Não há despesas por gerar.")
    return redirect(url_for("commitments.recurring"))


@bp.post("/financas/recorrentes/<int:item_id>/estado")
@permission_required("finance.manage")
def recurring_toggle(item_id):
    item = get_scoped_or_404(RecurringExpense, item_id)
    item.is_active = not item.is_active
    log_action("recurring.toggle", "recurring_expense", item.id, new={"active": item.is_active})
    db.session.commit()
    return redirect(url_for("commitments.recurring"))


# ---------------------------------------------------------------- adiantamentos

@bp.route("/salarios/adiantamentos", methods=["GET", "POST"])
@permission_required("payroll.view")
def advances():
    if request.method == "POST":
        if not current_user.can("payroll.manage"):
            return render_template("errors/error.html", code=403, title="Acesso negado", message=""), 403
        f = request.form
        _run(lambda: svc.grant_advance(g.company, current_user, f.get("employee_id", type=int),
                                       parse_date(f.get("date"), today()), f.get("amount"), f.get("installment"),
                                       f.get("bank_account_id", type=int), f.get("notes")),
             lambda _: "Adiantamento registado. Será descontado nas próximas folhas.")
        return redirect(url_for("commitments.advances"))
    items = scoped(SalaryAdvance).order_by(SalaryAdvance.date.desc(), SalaryAdvance.id.desc()).all()
    employees = scoped(Employee).filter(Employee.is_active.is_(True)).order_by(Employee.name).all()
    return render_template("commitments/advances.html", items=items, employees=employees,
                           banks=choices.bank_accounts(), today=today())


# ---------------------------------------------------------------- empréstimos

@bp.route("/financas/emprestimos", methods=["GET", "POST"])
@permission_required("treasury.view")
def loans():
    if request.method == "POST":
        if not current_user.can("treasury.manage"):
            return render_template("errors/error.html", code=403, title="Acesso negado", message=""), 403
        f = request.form
        _run(lambda: svc.create_loan(g.company, current_user, {
            "lender": f.get("lender"), "reference": f.get("reference"), "date": parse_date(f.get("date")),
            "principal": f.get("principal"), "annual_rate": f.get("annual_rate"),
            "months": f.get("months", type=int), "bank_account_id": f.get("bank_account_id", type=int)}),
             lambda _: "Empréstimo registado com o respectivo plano de prestações.")
        return redirect(url_for("commitments.loans"))
    items = scoped(Loan).order_by(Loan.date.desc()).all()
    return render_template("commitments/loans.html", items=items, banks=choices.bank_accounts(), today=today())


@bp.get("/financas/emprestimos/<int:loan_id>")
@permission_required("treasury.view")
def loan_detail(loan_id):
    return render_template("commitments/loan.html", loan=get_scoped_or_404(Loan, loan_id),
                           banks=choices.bank_accounts(), today=today())


@bp.post("/financas/emprestimos/<int:loan_id>/pagar")
@permission_required("treasury.manage")
def loan_pay(loan_id):
    loan = get_scoped_or_404(Loan, loan_id)
    _run(lambda: svc.pay_installment(loan, current_user, request.form.get("bank_account_id", type=int),
                                     parse_date(request.form.get("date"), today())),
         lambda i: f"Prestação {i.number} paga.")
    return redirect(url_for("commitments.loan_detail", loan_id=loan_id))


# ---------------------------------------------------------------- devoluções a fornecedor

@bp.route("/financas/despesas/<int:expense_id>/devolver", methods=["GET", "POST"])
@permission_required("stock.manage")
def supplier_return(expense_id):
    expense = get_scoped_or_404(Expense, expense_id)
    if request.method == "POST":
        quantities = {i.product_id: request.form.get(f"qty_{i.product_id}", "").strip() for i in expense.items}
        if _run(lambda: svc.return_to_supplier(expense, current_user, parse_date(request.form.get("date"), today()),
                                               quantities, request.form.get("reason")),
                lambda r: "Devolução registada e abatida na dívida ao fornecedor."):
            return redirect(url_for("finance.expense_detail", expense_id=expense_id))
        return redirect(url_for("commitments.supplier_return", expense_id=expense_id))
    return render_template("commitments/return.html", e=expense, rows=svc.returnable(expense), today=today())


# ---------------------------------------------------------------- cópia de segurança

@bp.post("/configuracoes/copia-seguranca")
@permission_required("admin.settings")
def backup():
    content = export_company(g.company)
    log_action("company.backup", "company", g.company.id, commit=True)
    return Response(content, mimetype="application/gzip", headers={
        "Content-Disposition": f'attachment; filename="financepro-{g.company.id}-{today():%Y%m%d}.json.gz"'})
