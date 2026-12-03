"""Recuperação de palavra-passe por email.

A ligação é assinada, expira em 30 minutos e deixa de servir assim que a palavra-passe muda.
O endereço base vem sempre de variáveis de ambiente (nunca do cabeçalho Host do pedido).
"""
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage

from flask import current_app, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.extensions import db
from app.models import LoginAttempt, User, utcnow

MAX_AGE = 30 * 60
MAX_REQUESTS = 3


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="password-reset")


def make_token(user: User) -> str:
    return _serializer().dumps({"id": user.id, "h": user.password_hash[-24:]})


def user_from_token(token: str) -> User | None:
    try:
        data = _serializer().loads(token, max_age=MAX_AGE)  # SignatureExpired é um BadSignature
    except BadSignature:
        return None
    user = db.session.get(User, data.get("id"))
    if user is None or not user.is_active or user.password_hash[-24:] != data.get("h"):
        return None
    return user


def is_configured() -> bool:
    cfg = current_app.config
    return bool(cfg.get("SMTP_HOST") and cfg.get("MAIL_FROM") and cfg.get("APP_BASE_URL"))


def send_mail(to: str, subject: str, body: str):
    cfg = current_app.config
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = cfg["MAIL_FROM"], to, subject
    msg.set_content(body)
    context = ssl.create_default_context()
    port = cfg["SMTP_PORT"]
    if port == 465:
        server = smtplib.SMTP_SSL(cfg["SMTP_HOST"], port, timeout=15, context=context)
    else:
        server = smtplib.SMTP(cfg["SMTP_HOST"], port, timeout=15)
    with server:
        if port != 465:
            server.starttls(context=context)
        if cfg.get("SMTP_USER"):
            server.login(cfg["SMTP_USER"], cfg.get("SMTP_PASSWORD") or "")
        server.send_message(msg)


def request_reset(email: str):
    """Não revela se a conta existe: o chamador mostra sempre a mesma mensagem."""
    key = f"reset:{email}"[:150]
    since = utcnow() - timedelta(minutes=30)
    if LoginAttempt.query.filter(LoginAttempt.email == key, LoginAttempt.created_at >= since).count() >= MAX_REQUESTS:
        return
    db.session.add(LoginAttempt(email=key, ip_address=None, success=False))
    db.session.commit()
    user = User.query.filter_by(email=email).first()
    if user is None or not user.is_active:
        return
    link = current_app.config["APP_BASE_URL"].rstrip("/") + url_for("auth.reset_password", token=make_token(user))
    try:
        send_mail(user.email, "FINANCE PRO — redefinir a palavra-passe",
                  f"Olá {user.name},\n\nPara definir uma nova palavra-passe abra a ligação abaixo "
                  f"(válida durante 30 minutos):\n\n{link}\n\nSe não pediu esta alteração, ignore esta mensagem.\n")
    except (OSError, smtplib.SMTPException):
        current_app.logger.exception("Falha ao enviar o email de recuperação")
