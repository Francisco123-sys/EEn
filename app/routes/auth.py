from urllib.parse import urlparse

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.extensions import db
from app.forms import ChangePasswordForm, LoginForm, TotpForm
from app.models import User, utcnow
from app.services import auth_service, password_reset
from app.services.audit_service import log_action

bp = Blueprint("auth", __name__)


def _safe_next(target):
    if target and urlparse(target).netloc == "" and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for("dashboard.index")


def _complete_login(user, remember):
    session.clear()
    login_user(user, remember=remember)
    session.permanent = True
    user.last_login_at = utcnow()
    log_action("auth.login", "user", user.id, user=user, company_id=user.company_id)
    db.session.commit()


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))
    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        ip = request.remote_addr
        if auth_service.is_locked(email, ip):
            flash("Demasiadas tentativas falhadas. Aguarde alguns minutos e tente novamente.", "danger")
            return render_template("auth/login.html", form=form), 429
        user = User.query.filter_by(email=email).first()
        if user is None or not user.check_password(form.password.data) or not user.is_active:
            auth_service.record_attempt(email, ip, False)
            log_action("auth.login_failed", "user", user.id if user else None, result="failure",
                       details=email, user=None, company_id=user.company_id if user else None, commit=True)
            flash("Credenciais inválidas.", "danger")
            return render_template("auth/login.html", form=form), 401
        auth_service.record_attempt(email, ip, True)
        nxt = _safe_next(request.args.get("next"))
        if user.totp_enabled:
            session.clear()
            session["2fa_user_id"] = user.id
            session["2fa_remember"] = bool(form.remember.data)
            session["2fa_next"] = nxt
            return redirect(url_for("auth.two_factor"))
        _complete_login(user, form.remember.data)
        if user.is_superadmin:
            flash("Recomendação de segurança: active a autenticação de dois factores no seu perfil.", "warning")
        return redirect(nxt)
    return render_template("auth/login.html", form=form)


@bp.route("/recuperar", methods=["GET", "POST"])
def forgot_password():
    configured = password_reset.is_configured()
    if request.method == "POST" and configured:
        password_reset.request_reset(request.form.get("email", "").strip().lower()[:140])
        flash("Se o email pertencer a uma conta activa, receberá uma ligação dentro de momentos.", "info")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html", configured=configured)


@bp.route("/redefinir/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = password_reset.user_from_token(token)
    if user is None:
        flash("A ligação é inválida ou expirou. Peça uma nova.", "danger")
        return redirect(url_for("auth.forgot_password"))
    if request.method == "POST":
        new = request.form.get("new", "")[:200]
        problems = auth_service.password_problems(new)
        if new != request.form.get("confirm", "")[:200]:
            flash("As palavras-passe não coincidem.", "danger")
        elif problems:
            flash("Palavra-passe fraca: " + ", ".join(problems) + ".", "danger")
        else:
            user.set_password(new)
            log_action("user.password_reset", "user", user.id, user=user, company_id=user.company_id)
            db.session.commit()
            flash("Palavra-passe alterada. Já pode iniciar sessão.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset.html")


@bp.route("/login/2fa", methods=["GET", "POST"])
def two_factor():
    uid = session.get("2fa_user_id")
    user = db.session.get(User, uid) if uid else None
    if user is None:
        return redirect(url_for("auth.login"))
    form = TotpForm()
    if form.validate_on_submit():
        if auth_service.is_locked(user.email, request.remote_addr):
            flash("Demasiadas tentativas falhadas. Aguarde alguns minutos.", "danger")
            return render_template("auth/two_factor.html", form=form), 429
        if auth_service.verify_totp(user.totp_secret, form.code.data):
            nxt, remember = session.get("2fa_next"), session.get("2fa_remember", False)
            _complete_login(user, remember)
            return redirect(_safe_next(nxt))
        auth_service.record_attempt(user.email, request.remote_addr, False)
        log_action("auth.2fa_failed", "user", user.id, result="failure", user=user,
                   company_id=user.company_id, commit=True)
        flash("Código inválido.", "danger")
    return render_template("auth/two_factor.html", form=form)


@bp.post("/logout")
@login_required
def logout():
    log_action("auth.logout", "user", current_user.id, commit=True)
    # A ordem importa: logout_user() marca na sessão que o cookie «manter sessão» tem de ser apagado.
    session.clear()
    logout_user()
    flash("Sessão terminada.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/perfil", methods=["GET", "POST"])
@login_required
def profile():
    pw_form = ChangePasswordForm(prefix="pw")
    totp_form = TotpForm(prefix="totp")
    if pw_form.validate_on_submit() and request.form.get("action") == "password":
        problems = auth_service.password_problems(pw_form.new.data)
        if not current_user.check_password(pw_form.current.data):
            flash("A palavra-passe actual está incorrecta.", "danger")
        elif problems:
            flash("Palavra-passe fraca: " + ", ".join(problems) + ".", "danger")
        else:
            current_user.set_password(pw_form.new.data)
            log_action("user.password_change", "user", current_user.id)
            db.session.commit()
            flash("Palavra-passe alterada.", "success")
            return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html", pw_form=pw_form, totp_form=totp_form,
                           pending_secret=session.get("totp_pending"),
                           totp_uri=auth_service.totp_uri(session["totp_pending"], current_user.email)
                           if session.get("totp_pending") else None)


@bp.post("/perfil/2fa/iniciar")
@login_required
def totp_start():
    session["totp_pending"] = auth_service.new_totp_secret()
    return redirect(url_for("auth.profile") + "#seguranca")


@bp.post("/perfil/2fa/activar")
@login_required
def totp_enable():
    form = TotpForm(prefix="totp")
    secret = session.get("totp_pending")
    if secret and form.validate_on_submit() and auth_service.verify_totp(secret, form.code.data):
        current_user.totp_secret = secret
        current_user.totp_enabled = True
        session.pop("totp_pending", None)
        log_action("user.2fa_enable", "user", current_user.id)
        db.session.commit()
        flash("Autenticação de dois factores activada.", "success")
    else:
        flash("Código inválido. Verifique a hora do telemóvel e tente de novo.", "danger")
    return redirect(url_for("auth.profile") + "#seguranca")


@bp.post("/perfil/2fa/desactivar")
@login_required
def totp_disable():
    form = TotpForm(prefix="totp")
    if form.validate_on_submit() and auth_service.verify_totp(current_user.totp_secret, form.code.data):
        current_user.totp_enabled = False
        current_user.totp_secret = None
        log_action("user.2fa_disable", "user", current_user.id)
        db.session.commit()
        flash("Autenticação de dois factores desactivada.", "warning")
    else:
        flash("Código inválido.", "danger")
    return redirect(url_for("auth.profile") + "#seguranca")
