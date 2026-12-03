"""Registo genérico de listagem + formulário para cadastros simples (sempre limitado à empresa activa)."""
from dataclasses import dataclass, field
from typing import Callable

from flask import flash, g, redirect, render_template, request, url_for
from sqlalchemy import or_

from app.extensions import db
from app.services.audit_service import log_action, snapshot
from app.utils.export import table_response
from app.utils.security import get_scoped_or_404, permission_required, scoped


@dataclass
class Crud:
    name: str                       # prefixo dos endpoints
    model: type
    form_cls: type
    title: str                      # singular
    title_plural: str
    url: str                        # ex.: "/clientes"
    columns: list                   # [(rótulo, attr|callable, formato)]
    view_perm: str
    manage_perm: str
    section: str = ""
    icon: str = "list"
    search: tuple = ("name",)
    order: Callable | None = None
    choices: dict = field(default_factory=dict)  # campo -> callable() -> [(valor, rótulo)]
    code_prefix: str | None = None  # gera código automático se vazio
    detail_endpoint: str | None = None
    validate: Callable | None = None  # (form, obj) -> lista de erros
    after_save: Callable | None = None
    help_text: str | None = None


def _value(obj, spec):
    return spec(obj) if callable(spec) else getattr(obj, spec)


def register(bp, cfg: Crud):
    list_ep, form_ep = f"{cfg.name}_list", f"{cfg.name}_form"

    @permission_required(cfg.view_perm)
    def list_view():
        q = request.args.get("q", "").strip()
        status = request.args.get("estado", "")
        query = scoped(cfg.model)
        if q:
            query = query.filter(or_(*[getattr(cfg.model, f).ilike(f"%{q}%") for f in cfg.search]))
        if status in ("activos", "inactivos") and hasattr(cfg.model, "is_active"):
            query = query.filter(cfg.model.is_active.is_(status == "activos"))
        query = query.order_by(*(cfg.order() if cfg.order else [cfg.model.id.desc()]))
        fmt = request.args.get("export")
        if fmt in ("csv", "xlsx", "pdf"):
            return table_response(fmt, cfg.name, cfg.title_plural, [c[0] for c in cfg.columns],
                                  [[_value(o, c[1]) for c in cfg.columns] for o in query.all()])
        page = query.paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False)
        rows = [(o, [(_value(o, c[1]), c[2] if len(c) > 2 else None) for c in cfg.columns]) for o in page.items]
        return render_template("crud/list.html", cfg=cfg, page=page, rows=rows, q=q, status=status,
                               list_ep=f"{bp.name}.{list_ep}", form_ep=f"{bp.name}.{form_ep}",
                               detail_ep=f"{bp.name}.{cfg.detail_endpoint}" if cfg.detail_endpoint else None,
                               has_active=hasattr(cfg.model, "is_active"))

    @permission_required(cfg.manage_perm)
    def form_view(obj_id=None):
        obj = get_scoped_or_404(cfg.model, obj_id) if obj_id else None
        form = cfg.form_cls(obj=obj)
        for fname, fn in cfg.choices.items():
            getattr(form, fname).choices = fn()
        if form.validate_on_submit():
            errors = []
            code_field = getattr(form, "code", None)
            if code_field is not None:
                code = (code_field.data or "").strip()
                if not code and cfg.code_prefix:
                    from app.services.finance import next_partner_code
                    code = next_partner_code(g.company, cfg.model, cfg.code_prefix)
                clash = scoped(cfg.model).filter(cfg.model.code == code)
                if obj is not None:
                    clash = clash.filter(cfg.model.id != obj.id)
                if not code:
                    errors.append("Indique o código.")
                elif clash.first():
                    errors.append(f"Já existe um registo com o código «{code}».")
                code_field.data = code
            if cfg.validate:
                errors += cfg.validate(form, obj) or []
            if errors:
                for e in errors:
                    flash(e, "danger")
            else:
                fields = [f.name for f in form if f.name not in ("csrf_token",)]
                old = snapshot(obj, fields) if obj else None
                is_new = obj is None
                if is_new:
                    obj = cfg.model(company_id=g.company.id)
                    db.session.add(obj)
                form.populate_obj(obj)
                for f in fields:  # campos monetários opcionais vazios -> 0
                    col = cfg.model.__table__.columns.get(f)
                    if (col is not None and getattr(obj, f) is None and not col.nullable and col.default is not None
                            and not callable(col.default.arg)):
                        setattr(obj, f, col.default.arg)
                db.session.flush()
                if cfg.after_save:
                    cfg.after_save(obj, form, is_new)
                log_action(f"{cfg.name}.{'create' if is_new else 'update'}", cfg.model.__tablename__, obj.id,
                           old=old, new=snapshot(obj, fields))
                db.session.commit()
                flash(f"{cfg.title} gravado(a).", "success")
                if cfg.detail_endpoint:
                    return redirect(url_for(f"{bp.name}.{cfg.detail_endpoint}", obj_id=obj.id))
                return redirect(url_for(f"{bp.name}.{list_ep}"))
        return render_template("crud/form.html", cfg=cfg, form=form, obj=obj, list_ep=f"{bp.name}.{list_ep}")

    list_view.__name__ = list_ep
    form_view.__name__ = form_ep
    bp.add_url_rule(cfg.url, list_ep, list_view)
    bp.add_url_rule(f"{cfg.url}/novo", form_ep, form_view, methods=["GET", "POST"])
    bp.add_url_rule(f"{cfg.url}/<int:obj_id>/editar", form_ep, form_view, methods=["GET", "POST"])
