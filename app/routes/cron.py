"""Verificação diária invocada por um agendador HTTP (Vercel Cron).

Só funciona com CRON_SECRET definido; a Vercel envia-o em «Authorization: Bearer …».
"""
import hmac

from flask import Blueprint, abort, current_app, jsonify, request

from app.extensions import db
from app.models import Company

bp = Blueprint("cron", __name__)


@bp.get("/cron/checks")
def checks():
    secret = current_app.config.get("CRON_SECRET")
    if not secret:
        abort(404)
    sent = request.headers.get("Authorization", "")
    if not hmac.compare_digest(sent.encode(), f"Bearer {secret}".encode()):
        abort(403)
    from app.services.alerts import run_all_checks
    total = 0
    for company in Company.query.filter_by(is_active=True).all():
        run_all_checks(company)
        db.session.commit()
        total += 1
    return jsonify(status="ok", companies=total)
