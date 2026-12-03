"""Assistente de consulta (só leitura)."""
from flask import Blueprint, g, render_template, request
from flask_login import current_user, login_required

from app.services import assistant
from app.utils.security import company_required, permission_required

bp = Blueprint("assistant", __name__)


@bp.get("/assistente")
@login_required
@company_required
@permission_required("dashboard.view")
def index():
    question = request.args.get("q", "").strip()[:300]
    answer = assistant.ask(g.company, current_user, question) if question else None
    return render_template("assistant/index.html", question=question, answer=answer,
                           suggestions=assistant.SUGGESTIONS)
