from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy import or_

from app.extensions import db
from app.forms import RiskForm
from app.models import RISK_CATEGORIES, RISK_STATUSES, Risk, risk_band
from app.services.audit_service import log_action, snapshot
from app.utils.export import csv_response
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("risks", __name__, url_prefix="/riscos")

RISK_FIELDS = ("code", "title", "category", "description", "cause", "consequence", "probability", "impact",
               "existing_controls", "residual_probability", "residual_impact", "owner", "mitigation_plan",
               "due_date", "status")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


@bp.get("/")
@permission_required("risks.view")
def index():
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "")
    status = request.args.get("status", "")
    basis = "residual" if request.args.get("basis") == "residual" else "inherent"
    query = scoped(Risk)
    if q:
        query = query.filter(or_(Risk.code.ilike(f"%{q}%"), Risk.title.ilike(f"%{q}%"), Risk.owner.ilike(f"%{q}%")))
    if category:
        query = query.filter(Risk.category == category)
    if status in RISK_STATUSES:
        query = query.filter(Risk.status == status)
    risks = query.order_by(Risk.code).all()
    risks.sort(key=lambda r: r.inherent_score if basis == "inherent" else r.residual_score, reverse=True)
    if request.args.get("export") == "csv":
        return csv_response("matriz-riscos.csv",
                            ["codigo", "risco", "categoria", "P", "I", "inerente", "P_res", "I_res", "residual",
                             "responsavel", "estado"],
                            [(r.code, r.title, r.category, r.probability, r.impact, r.inherent_score,
                              r.residual_probability, r.residual_impact, r.residual_score, r.owner, r.status_label)
                             for r in risks])
    # heatmap[impacto][probabilidade] = lista de riscos
    heat = {(p, i): [] for p in range(1, 6) for i in range(1, 6)}
    for r in risks:
        key = (r.probability, r.impact) if basis == "inherent" else (r.residual_probability, r.residual_impact)
        heat[key].append(r)
    return render_template("risks/index.html", risks=risks, heat=heat, band=risk_band, q=q, category=category,
                           status=status, basis=basis, categories=RISK_CATEGORIES, statuses=RISK_STATUSES)


@bp.route("/novo", methods=["GET", "POST"])
@bp.route("/<int:risk_id>/editar", methods=["GET", "POST"])
@permission_required("risks.manage")
def form(risk_id=None):
    risk = get_scoped_or_404(Risk, risk_id) if risk_id else None
    f = RiskForm(obj=risk)
    if request.method == "GET" and risk is None:
        f.code.data = f"R-{scoped(Risk).count() + 1:03d}"
    if f.validate_on_submit():
        clash = scoped(Risk).filter(Risk.code == f.code.data.strip())
        if risk:
            clash = clash.filter(Risk.id != risk.id)
        if clash.first():
            f.code.errors.append("Já existe um risco com este código.")
        else:
            old = snapshot(risk, RISK_FIELDS) if risk else None
            if risk is None:
                risk = Risk(company_id=g.company.id)
                db.session.add(risk)
            f.populate_obj(risk)
            risk.code = risk.code.strip()
            db.session.flush()
            log_action("risk.update" if old else "risk.create", "risk", risk.id, old=old,
                       new=snapshot(risk, RISK_FIELDS))
            db.session.commit()
            flash(f"Risco {risk.code} gravado.", "success")
            return redirect(url_for("risks.index"))
    return render_template("risks/form.html", form=f, risk=risk)
