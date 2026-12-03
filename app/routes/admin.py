from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.forms import CompanyForm, UserForm
from app.models import AuditLog, Company, Permission, Role, User
from app.services.audit_service import log_action, snapshot
from app.services.auth_service import password_problems
from app.services.chart_of_accounts import install_chart
from app.services.permissions import AUDITOR_FORBIDDEN
from app.utils.export import csv_response
from app.utils.security import permission_required

bp = Blueprint("admin", __name__, url_prefix="/administracao")

COMPANY_FIELDS = ("name", "nuit", "activity", "address", "phone", "email", "legal_representative", "share_capital",
                  "currency", "fiscal_year_start_month", "tax_regime", "bank_details")


@bp.before_request
@login_required
def _guard():
    pass


# ================================================================ empresas

@bp.get("/empresas")
@permission_required("admin.companies")
def companies():
    q = request.args.get("q", "").strip()
    query = Company.query
    if q:
        query = query.filter(or_(Company.name.ilike(f"%{q}%"), Company.nuit.ilike(f"{q}%")))
    return render_template("settings/companies.html", companies=query.order_by(Company.name).all(), q=q)


@bp.route("/empresas/nova", methods=["GET", "POST"])
@bp.route("/empresas/<int:company_id>/editar", methods=["GET", "POST"])
@permission_required("admin.companies")
def company_form(company_id=None):
    company = db.get_or_404(Company, company_id) if company_id else None
    form = CompanyForm(obj=company)
    if form.validate_on_submit():
        clash = Company.query.filter(Company.nuit == form.nuit.data.strip())
        if company:
            clash = clash.filter(Company.id != company.id)
        if clash.first():
            form.nuit.errors.append("Já existe uma empresa com este NUIT.")
        else:
            old = snapshot(company, COMPANY_FIELDS) if company else None
            is_new = company is None
            if is_new:
                company = Company()
                db.session.add(company)
            for f in COMPANY_FIELDS:
                if f == "share_capital":
                    company.share_capital = form.share_capital.decimal or 0
                else:
                    value = getattr(form, f).data
                    setattr(company, f, value.strip() if isinstance(value, str) else value)
            db.session.flush()
            if is_new and form.install_chart.data:
                install_chart(company.id)
            log_action("company.update" if old else "company.create", "company", company.id, old=old,
                       new=snapshot(company, COMPANY_FIELDS), company_id=company.id)
            db.session.commit()
            flash(f"Empresa «{company.name}» gravada.", "success")
            return redirect(url_for("admin.companies"))
    return render_template("settings/company_form.html", form=form, company=company)


@bp.post("/empresas/<int:company_id>/estado")
@permission_required("admin.companies")
def company_toggle(company_id):
    company = db.get_or_404(Company, company_id)
    company.is_active = not company.is_active
    log_action("company.toggle", "company", company.id, new={"is_active": company.is_active}, company_id=company.id)
    db.session.commit()
    flash(f"Empresa {'activada' if company.is_active else 'desactivada'}.", "info")
    return redirect(url_for("admin.companies"))


@bp.post("/empresas/<int:company_id>/seleccionar")
def company_switch(company_id):
    if not current_user.is_superadmin:
        abort(403)
    company = db.get_or_404(Company, company_id)
    if not company.is_active:
        abort(404)
    session["company_id"] = company.id
    log_action("company.switch", "company", company.id, company_id=company.id)
    db.session.commit()
    flash(f"Empresa activa: {company.name}", "info")
    return redirect(url_for("dashboard.index"))


# ================================================================ utilizadores

def _users_query():
    q = User.query
    if not current_user.is_superadmin:
        q = q.filter(User.company_id == g.company.id) if g.company else q.filter(False)
    return q


def _role_choices():
    roles = Role.query.order_by(Role.name).all()
    if not current_user.is_superadmin:
        roles = [r for r in roles if r.code != "superadmin"]
    return [(r.id, r.name) for r in roles]


@bp.get("/utilizadores")
@permission_required("admin.users")
def users():
    q = request.args.get("q", "").strip()
    query = _users_query()
    if q:
        query = query.filter(or_(User.name.ilike(f"%{q}%"), User.email.ilike(f"%{q}%")))
    return render_template("settings/users.html", users=query.order_by(User.name).all(), q=q)


@bp.route("/utilizadores/novo", methods=["GET", "POST"])
@bp.route("/utilizadores/<int:user_id>/editar", methods=["GET", "POST"])
@permission_required("admin.users")
def user_form(user_id=None):
    user = _users_query().filter(User.id == user_id).first_or_404() if user_id else None
    form = UserForm(obj=user)
    if current_user.is_superadmin:
        form.company_id.choices = [(0, "— Todas (apenas Super Administrador) —")] + [
            (c.id, c.name) for c in Company.query.order_by(Company.name)]
    else:
        form.company_id.choices = [(g.company.id, g.company.name)]
    form.roles.choices = _role_choices()
    if request.method == "GET" and user:
        form.roles.data = [r.id for r in user.roles]
        form.company_id.data = user.company_id or 0
        form.is_active.data = user.is_active_flag
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        roles = Role.query.filter(Role.id.in_(form.roles.data)).all()
        allowed = {rid for rid, _ in form.roles.choices}
        is_super = any(r.code == "superadmin" for r in roles)
        company_id = form.company_id.data or None
        clash = User.query.filter(User.email == email)
        if user:
            clash = clash.filter(User.id != user.id)
        errors = []
        if clash.first():
            errors.append("Já existe um utilizador com este email.")
        if any(r.id not in allowed for r in roles):
            errors.append("Perfil não permitido.")
        if not is_super and company_id is None:
            errors.append("Utilizadores que não sejam Super Administrador têm de pertencer a uma empresa.")
        if user is None and not form.password.data:
            errors.append("Defina uma palavra-passe inicial.")
        if form.password.data and password_problems(form.password.data):
            errors.append("Palavra-passe fraca: " + ", ".join(password_problems(form.password.data)) + ".")
        if user and user.id == current_user.id and not form.is_active.data:
            errors.append("Não pode desactivar a sua própria conta.")
        if errors:
            for e in errors:
                flash(e, "danger")
        else:
            old = ({**snapshot(user, ("name", "email", "company_id", "is_active_flag")),
                    "roles": [r.code for r in user.roles]} if user else None)
            if user is None:
                user = User()
                db.session.add(user)
            user.name = form.name.data.strip()
            user.email = email
            user.company_id = None if is_super else company_id
            user.roles = roles
            user.is_active_flag = form.is_active.data
            if form.password.data:
                user.set_password(form.password.data)
            db.session.flush()
            log_action("user.update" if old else "user.create", "user", user.id, old=old,
                       new={**snapshot(user, ("name", "email", "company_id", "is_active_flag")),
                            "roles": [r.code for r in user.roles], "password_changed": bool(form.password.data)})
            db.session.commit()
            flash(f"Utilizador {user.email} gravado.", "success")
            return redirect(url_for("admin.users"))
    return render_template("settings/user_form.html", form=form, user=user)


# ================================================================ perfis e permissões

@bp.route("/perfis", methods=["GET", "POST"])
@permission_required("admin.roles")
def roles():
    all_roles = Role.query.order_by(Role.id).all()
    perms = Permission.query.order_by(Permission.module, Permission.code).all()
    if request.method == "POST":
        by_id = {p.id: p for p in perms}
        violations = []
        for role in all_roles:
            if role.code == "superadmin":
                continue  # tem sempre todas as permissões
            selected = {int(pid) for pid in request.form.getlist(f"role_{role.id}") if pid.isdigit()}
            new_perms = [by_id[pid] for pid in selected if pid in by_id]
            if role.code.startswith("auditor") and AUDITOR_FORBIDDEN & {p.code for p in new_perms}:
                violations.append(role.name)
                continue
            old = sorted(p.code for p in role.permissions)
            if old != sorted(p.code for p in new_perms):
                role.permissions = new_perms
                log_action("role.permissions", "role", role.id, old={"permissions": old},
                           new={"permissions": sorted(p.code for p in new_perms)})
        db.session.commit()
        if violations:
            flash("Segregação de funções: auditores não podem criar, aprovar, contabilizar ou estornar lançamentos. "
                  "Alterações ignoradas para: " + ", ".join(violations), "danger")
        else:
            flash("Permissões actualizadas.", "success")
        return redirect(url_for("admin.roles"))
    modules = {}
    for p in perms:
        modules.setdefault(p.module, []).append(p)
    return render_template("settings/roles.html", roles=all_roles, modules=modules)


# ================================================================ registo de actividades

@bp.get("/registo")
@permission_required("admin.logs")
def logs():
    query = AuditLog.query
    if not current_user.is_superadmin:
        query = query.filter(AuditLog.company_id == g.company.id)
    action = request.args.get("action", "").strip()
    user_q = request.args.get("user", "").strip()
    result = request.args.get("result", "")
    if action:
        query = query.filter(AuditLog.action.ilike(f"{action}%"))
    if user_q:
        query = query.filter(AuditLog.user_email.ilike(f"%{user_q}%"))
    if result in ("success", "failure"):
        query = query.filter(AuditLog.result == result)
    query = query.order_by(AuditLog.id.desc())
    if request.args.get("export") == "csv":
        return csv_response("registo-actividades.csv",
                            ["data_utc", "utilizador", "accao", "entidade", "id", "resultado", "ip", "detalhes"],
                            [(l.created_at.isoformat(timespec="seconds"), l.user_email, l.action, l.entity,
                              l.entity_id, l.result, l.ip_address, l.details) for l in query.limit(10000)])
    page = query.paginate(page=request.args.get("page", 1, type=int), per_page=30, error_out=False)
    return render_template("settings/logs.html", page=page, action=action, user_q=user_q, result=result)
