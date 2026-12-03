from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Expense, JournalEntry, Notification, Payroll
from app.utils.dates import date_range
from app.utils.security import company_required, permission_required, scoped

bp = Blueprint("dashboard", __name__)


@bp.get("/")
def home():
    return redirect(url_for("dashboard.index") if current_user.is_authenticated else url_for("auth.login"))


@bp.get("/dashboard")
@login_required
@company_required
@permission_required("dashboard.view")
def index():
    start, end = date_range(request.args, g.company)
    to_approve, to_post, expenses, payrolls = [], [], [], []
    if current_user.can("accounting.approve"):
        to_approve = (scoped(JournalEntry).filter(JournalEntry.status == "pending")
                      .order_by(JournalEntry.date).limit(6).all())
        expenses = scoped(Expense).filter_by(status="pending").order_by(Expense.date).limit(6).all()
        payrolls = scoped(Payroll).filter_by(status="draft").all()
    if current_user.can("accounting.post"):
        to_post = (scoped(JournalEntry).filter(JournalEntry.status == "approved")
                   .order_by(JournalEntry.date).limit(6).all())
    return render_template("dashboard/index.html", start=start, end=end, to_approve=to_approve, to_post=to_post,
                           expenses=expenses, payrolls=[p for p in payrolls if p.created_by_id != current_user.id])


@bp.get("/notificacoes")
@login_required
def notifications():
    only_unread = request.args.get("nao_lidas") == "1"
    q = Notification.query.filter_by(user_id=current_user.id)
    if only_unread:
        q = q.filter_by(is_read=False)
    page = q.order_by(Notification.created_at.desc()).paginate(page=request.args.get("page", 1, type=int),
                                                               per_page=30, error_out=False)
    return render_template("dashboard/notifications.html", page=page, only_unread=only_unread)


@bp.post("/notificacoes/todas-lidas")
@login_required
def notifications_read_all():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    flash("Todas as notificações marcadas como lidas.", "info")
    return redirect(url_for("dashboard.notifications"))


@bp.post("/notificacoes/verificar")
@login_required
@company_required
def notifications_check():
    from app.services.alerts import generate_alerts
    n = generate_alerts(g.company)
    db.session.commit()
    flash(f"Verificação concluída: {n} nova(s) notificação(ões) geradas para a equipa.", "success")
    return redirect(url_for("dashboard.notifications"))
