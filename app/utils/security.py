"""Controlo de acesso (RBAC) e isolamento de dados entre empresas."""
from functools import wraps

from flask import abort, g, session
from flask_login import current_user

from app.extensions import db
from app.models import Company


def permission_required(*codes):
    """Exige que o utilizador tenha TODAS as permissões indicadas."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401)
            if not all(current_user.can(c) for c in codes):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def resolve_current_company():
    """Define g.company. Utilizadores normais ficam presos à sua empresa;
    o Super Administrador escolhe a empresa activa (guardada na sessão)."""
    g.company = None
    if not current_user.is_authenticated:
        return
    if current_user.is_superadmin:
        cid = session.get("company_id")
        company = db.session.get(Company, cid) if cid else None
        if company is None:
            company = Company.query.filter_by(is_active=True).order_by(Company.id).first()
            if company:
                session["company_id"] = company.id
        g.company = company
    else:
        g.company = current_user.company if current_user.company and current_user.company.is_active else None


def company_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("company") is None:
            abort(409, description="Nenhuma empresa activa associada a este utilizador.")
        return view(*args, **kwargs)
    return wrapped


def scoped(model):
    """Query limitada à empresa activa. Usar SEMPRE em dados de empresa."""
    return model.query.filter(model.company_id == g.company.id)


def get_scoped_or_404(model, obj_id):
    obj = db.session.get(model, obj_id)
    if obj is None or obj.company_id != g.company.id:
        abort(404)
    return obj
