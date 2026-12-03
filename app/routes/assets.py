"""Fase 4: activos fixos e depreciações."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.forms import AssetForm
from app.models import ASSET_CATEGORIES, Asset, JournalEntry
from app.services import assets as svc
from app.services.accounting import AccountingError
from app.services.documents import attachments
from app.utils import choices
from app.utils.crud import Crud, register
from app.utils.dates import today
from app.utils.money import ZERO
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("assets", __name__, url_prefix="/activos")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def _validate(form, obj):
    errors = []
    value = form.acquisition_value.data
    residual = form.residual_value.data or ZERO
    if value is None or value <= 0:
        errors.append("O valor de aquisição tem de ser positivo.")
    elif residual < 0 or residual >= value:
        errors.append("O valor residual tem de ser ≥ 0 e inferior ao valor de aquisição.")
    if obj is not None and obj.depreciations and (
            value != obj.acquisition_value or form.useful_life_months.data != obj.useful_life_months
            or form.method.data != obj.method or residual != obj.residual_value):
        errors.append("O activo já tem depreciações contabilizadas: valor, vida útil, método e valor residual "
                      "não podem ser alterados.")
    return errors


register(bp, Crud(
    name="assets", model=Asset, form_cls=AssetForm, title="Activo", title_plural="Activos fixos", url="/lista",
    section="Activos", icon="building-2", view_perm="assets.view", manage_perm="assets.manage",
    search=("name", "code", "location", "responsible"), order=lambda: [Asset.code], detail_endpoint="detail",
    validate=_validate, choices={"supplier_id": choices.suppliers, "cost_center_id": choices.cost_centers},
    help_text="O registo do activo não gera lançamento de aquisição: registe a compra como despesa na conta de activos "
              "(32) para evitar duplicação. As depreciações são calculadas e contabilizadas aqui.",
    columns=[("Código", "code"), ("Designação", "name"), ("Categoria", "category"),
             ("Aquisição", "acquisition_date", "date"), ("Valor", "acquisition_value", "money"),
             ("Dep. acumulada", "accumulated", "money"), ("Valor líquido", "net_book_value", "money"),
             ("Estado", "status_label")]))


@bp.get("/")
@permission_required("assets.view")
def index():
    assets = scoped(Asset).order_by(Asset.code).all()
    by_cat = {c: [ZERO, ZERO] for c in ASSET_CATEGORIES}
    for a in assets:
        by_cat[a.category][0] += a.acquisition_value
        by_cat[a.category][1] += a.net_book_value
    runs = (scoped(JournalEntry).filter_by(source_type="depreciation")
            .order_by(JournalEntry.date.desc()).limit(12).all())
    return render_template("assets/index.html", assets=assets, by_cat={k: v for k, v in by_cat.items() if v[0]},
                           runs=runs, today=today(),
                           totals=(sum((a.acquisition_value for a in assets), ZERO),
                                   sum((a.accumulated for a in assets), ZERO),
                                   sum((a.net_book_value for a in assets), ZERO)))


@bp.get("/<int:obj_id>")
@permission_required("assets.view")
def detail(obj_id):
    a = get_scoped_or_404(Asset, obj_id)
    return render_template("assets/detail.html", a=a, schedule=svc.schedule(a),
                           documents=attachments(g.company.id, "asset", a.id))


@bp.post("/depreciacoes")
@permission_required("assets.manage")
def run():
    year, month = request.form.get("year", type=int), request.form.get("month", type=int)
    if not year or not month or not 1 <= month <= 12:
        abort(400)
    try:
        entry, n, total = svc.run_depreciation(g.company, current_user, year, month)
        db.session.commit()
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash(f"{n} quota(s) de depreciação contabilizada(s) ({entry.reference}), total {total}.", "success")
    return redirect(url_for("assets.index"))
