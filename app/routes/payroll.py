"""Fase 4: colaboradores e processamento salarial."""
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.forms import EmployeeForm
from app.models import BankAccount, Employee, Payroll, PayrollItem
from app.services import payroll as svc
from app.services.accounting import AccountingError
from app.services.documents import attachments
from app.utils import choices
from app.utils.crud import Crud, register
from app.utils.dates import parse_date, today
from app.utils.export import table_response
from app.utils.pdf import payslip_pdf
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("payroll", __name__, url_prefix="/salarios")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def _validate_employee(form, obj):
    errors = []
    if form.base_salary.data is None or form.base_salary.data <= 0:
        errors.append("O salário base tem de ser positivo.")
    if form.end_date.data and form.end_date.data < form.hire_date.data:
        errors.append("O fim do contrato é anterior à admissão.")
    if form.allowances.data is not None and form.allowances.data < 0:
        errors.append("Subsídios não podem ser negativos.")
    return errors


register(bp, Crud(
    name="employees", model=Employee, form_cls=EmployeeForm, title="Colaborador", title_plural="Colaboradores",
    url="/colaboradores", section="Salários", icon="users", view_perm="payroll.view", manage_perm="payroll.manage",
    search=("name", "code", "nuit", "position"), order=lambda: [Employee.name], detail_endpoint="employee_detail",
    validate=_validate_employee,
    choices={"department_id": choices.departments, "cost_center_id": choices.cost_centers},
    columns=[("N.º", "code"), ("Nome", "name"), ("Cargo", "position"),
             ("Departamento", lambda e: e.department.name if e.department else ""), ("Contrato", "contract_label"),
             ("Salário base", "base_salary", "money"), ("Activo", "is_active", "bool")]))


@bp.get("/colaboradores/<int:obj_id>")
@permission_required("payroll.view")
def employee_detail(obj_id):
    e = get_scoped_or_404(Employee, obj_id)
    history = (PayrollItem.query.join(Payroll).filter(PayrollItem.employee_id == e.id)
               .order_by(Payroll.year.desc(), Payroll.month.desc()).all())
    return render_template("payroll/employee.html", e=e, history=history,
                           documents=attachments(g.company.id, "employee", e.id))


@bp.get("/folhas")
@permission_required("payroll.view")
def payrolls():
    items = scoped(Payroll).order_by(Payroll.year.desc(), Payroll.month.desc()).all()
    return render_template("payroll/payrolls.html", items=items, today=today())


@bp.post("/folhas/nova")
@permission_required("payroll.manage")
def payroll_new():
    year, month = request.form.get("year", type=int), request.form.get("month", type=int)
    if not year or not month or not 1 <= month <= 12:
        abort(400)
    try:
        p = svc.create_payroll(g.company, current_user, year, month)
        db.session.commit()
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("payroll.payrolls"))
    flash(f"Folha {p.label} criada com {len(p.items)} colaborador(es).", "success")
    return redirect(url_for("payroll.payroll_detail", payroll_id=p.id))


@bp.get("/folhas/<int:payroll_id>")
@permission_required("payroll.view")
def payroll_detail(payroll_id):
    p = get_scoped_or_404(Payroll, payroll_id)
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, f"folha-{p.year}-{p.month:02d}", f"Folha salarial {p.label}",
                              ["N.º", "Colaborador", "Base", "Subsídios", "H. extra", "Faltas", "Bruto", "INSS", "IRPS",
                               "Outros", "Adiantamento", "Líquido", "INSS entidade"],
                              [(i.employee.code, i.employee.name, i.base_salary, i.allowances, i.overtime_amount,
                                i.absence_deduction, i.gross, i.inss_employee, i.irps, i.other_deductions,
                                i.advance_deduction, i.net,
                                i.inss_employer) for i in p.items])
    return render_template("payroll/payroll.html", p=p, by_dept=svc.cost_by_department(p),
                           banks=choices.bank_accounts(), today=today())


@bp.post("/folhas/<int:payroll_id>/<action>")
@login_required
def payroll_action(payroll_id, action):
    p = get_scoped_or_404(Payroll, payroll_id)
    perms = {"recalcular": "payroll.manage", "aprovar": "accounting.approve", "contabilizar": "payroll.manage",
             "pagar": "payroll.manage", "eliminar": "payroll.manage"}
    if action not in perms:
        abort(404)
    if not current_user.can(perms[action]):
        abort(403)
    try:
        if action == "recalcular":
            svc.update_variables(p, request.form)
            msg = "Folha recalculada."
        elif action == "aprovar":
            svc.approve_payroll(p, current_user)
            msg = "Folha aprovada."
        elif action == "contabilizar":
            e = svc.post_payroll(p, current_user)
            msg = f"Folha contabilizada ({e.reference}); obrigações de IRPS e INSS criadas."
        elif action == "pagar":
            bank = get_scoped_or_404(BankAccount, request.form.get("bank_account_id", type=int))
            e = svc.pay_salaries(p, current_user, bank, parse_date(request.form.get("date"), today()))
            msg = f"Salários pagos ({e.reference})."
        else:
            if p.status != "draft":
                raise AccountingError("Só folhas em preparação podem ser eliminadas.")
            db.session.delete(p)
            db.session.commit()
            flash("Folha eliminada.", "info")
            return redirect(url_for("payroll.payrolls"))
        db.session.commit()
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash(msg, "success")
    return redirect(url_for("payroll.payroll_detail", payroll_id=payroll_id))


@bp.get("/folhas/<int:payroll_id>/recibo/<int:item_id>")
@permission_required("payroll.view")
def payslip(payroll_id, item_id):
    p = get_scoped_or_404(Payroll, payroll_id)
    item = db.session.get(PayrollItem, item_id)
    if item is None or item.payroll_id != p.id:
        abort(404)
    return Response(payslip_pdf(item, p), mimetype="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="recibo-{item.employee.code}-{p.year}-{p.month:02d}.pdf"'})
