"""Configurações da empresa: contas do sistema, limites, estrutura organizacional e logótipo."""
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.forms import BranchForm, CostCenterForm, DepartmentForm
from app.models import Account, Branch, CostCenter, Department
from app.services import documents as docs
from app.services.accounting import AccountingError
from app.services.audit_service import log_action
from app.services.chart_of_accounts import install_chart
from app.services.settings import SYSTEM_ACCOUNTS, account_code, get_setting, set_setting
from app.utils import choices
from app.utils.crud import Crud, register
from app.utils.security import company_required, permission_required, scoped

bp = Blueprint("settings", __name__, url_prefix="/configuracoes")

NUMERIC_SETTINGS = {
    "expense_two_level_threshold": ("Despesas com duas aprovações acima de (MT)", Decimal("0"), Decimal("1e12")),
    "overtime_multiplier": ("Multiplicador das horas extraordinárias", Decimal("1"), Decimal("5")),
    "working_days_month": ("Dias úteis por mês (cálculo de faltas)", Decimal("1"), Decimal("31")),
    "working_hours_day": ("Horas de trabalho por dia", Decimal("1"), Decimal("24")),
}


@bp.before_request
@login_required
@company_required
def _guard():
    pass


@bp.route("/", methods=["GET", "POST"])
@permission_required("admin.settings")
def index():
    if request.method == "POST":
        errors, changes = [], {}
        for key in SYSTEM_ACCOUNTS:
            code = (request.form.get(f"account.{key}") or "").strip()
            acc = scoped(Account).filter_by(code=code).first()
            if acc is None or not acc.allows_posting:
                errors.append(f"«{SYSTEM_ACCOUNTS[key][1]}»: a conta {code or '(vazia)'} não existe ou é de agregação.")
            else:
                changes[f"account.{key}"] = code
        for key, (label, lo, hi) in NUMERIC_SETTINGS.items():
            try:
                v = Decimal((request.form.get(key) or "").replace(" ", "").replace(",", "."))
                if not lo <= v <= hi:
                    raise InvalidOperation
                changes[key] = str(v)
            except InvalidOperation:
                errors.append(f"«{label}»: valor inválido.")
        if errors:
            for e in errors:
                flash(e, "danger")
        else:
            old = {k: get_setting(g.company.id, k) for k in changes}
            for k, v in changes.items():
                set_setting(g.company.id, k, v)
            log_action("settings.update", "company", g.company.id, old=old, new=changes)
            db.session.commit()
            flash("Configurações gravadas.", "success")
            return redirect(url_for("settings.index"))
    mapping = {k: account_code(g.company.id, k) for k in SYSTEM_ACCOUNTS}
    values = {k: get_setting(g.company.id, k) for k in NUMERIC_SETTINGS}
    return render_template("settings/company_settings.html", system_accounts=SYSTEM_ACCOUNTS, mapping=mapping,
                           accounts=choices.accounts(), numeric=NUMERIC_SETTINGS, values=values)


@bp.post("/plano-base")
@permission_required("accounting.accounts")
def sync_chart():
    before = scoped(Account).count()
    install_chart(g.company.id)
    db.session.commit()
    flash(f"{scoped(Account).count() - before} conta(s) base em falta acrescentada(s).", "success")
    return redirect(url_for("settings.index"))


@bp.post("/logotipo")
@permission_required("admin.settings")
def logo():
    file = request.files.get("file")
    if not file or not file.filename.lower().rsplit(".", 1)[-1] in ("png", "jpg", "jpeg"):
        flash("Carregue uma imagem PNG ou JPG.", "danger")
        return redirect(url_for("settings.index"))
    try:
        doc, _ = docs.save_document(g.company.id, current_user, file, "Logótipo", "Logótipo", "company", g.company.id)
        g.company.logo_document_id = doc.id
        db.session.commit()
        flash("Logótipo actualizado.", "success")
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("settings.index"))


register(bp, Crud(
    name="departments", model=Department, form_cls=DepartmentForm, title="Departamento", title_plural="Departamentos",
    url="/departamentos", section="Configurações", icon="network", view_perm="admin.settings",
    manage_perm="admin.settings", search=("name", "code"), order=lambda: [Department.code],
    columns=[("Código", "code"), ("Designação", "name"), ("Activo", "is_active", "bool")]))

register(bp, Crud(
    name="cost_centers", model=CostCenter, form_cls=CostCenterForm, title="Centro de custos",
    title_plural="Centros de custos", url="/centros-custos", section="Configurações", icon="target",
    view_perm="admin.settings", manage_perm="admin.settings", search=("name", "code"), order=lambda: [CostCenter.code],
    choices={"department_id": choices.departments},
    columns=[("Código", "code"), ("Designação", "name"),
             ("Departamento", lambda c: c.department.name if c.department else ""), ("Activo", "is_active", "bool")]))

register(bp, Crud(
    name="branches", model=Branch, form_cls=BranchForm, title="Filial", title_plural="Filiais", url="/filiais",
    section="Configurações", icon="map-pin", view_perm="admin.settings", manage_perm="admin.settings",
    search=("name", "code", "address"), order=lambda: [Branch.code],
    columns=[("Código", "code"), ("Designação", "name"), ("Endereço", "address"), ("Activa", "is_active", "bool")]))
