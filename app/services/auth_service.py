"""Autenticação: limitação de tentativas e autenticação de dois factores (TOTP)."""
from datetime import timedelta

import pyotp
from flask import current_app

from app.extensions import db
from app.models import LoginAttempt, utcnow


def is_locked(email: str, ip: str | None) -> bool:
    window = utcnow() - timedelta(minutes=current_app.config["LOGIN_LOCK_MINUTES"])
    limit = current_app.config["LOGIN_MAX_ATTEMPTS"]
    q = LoginAttempt.query.filter(LoginAttempt.created_at >= window, LoginAttempt.success.is_(False))
    by_email = q.filter(LoginAttempt.email == email).count()
    by_ip = q.filter(LoginAttempt.ip_address == ip).count() if ip else 0
    # Por IP permite-se mais margem (vários utilizadores atrás do mesmo NAT).
    return by_email >= limit or by_ip >= limit * 4


def record_attempt(email: str, ip: str | None, success: bool):
    db.session.add(LoginAttempt(email=email, ip_address=ip, success=success))
    db.session.commit()


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="FINANCE PRO")


def verify_totp(secret: str | None, code: str | None) -> bool:
    if not secret or not code:
        return False
    code = code.strip().replace(" ", "")
    return code.isdigit() and pyotp.TOTP(secret).verify(code, valid_window=1)


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < 10:
        problems.append("mínimo de 10 caracteres")
    if not any(c.isupper() for c in password) or not any(c.islower() for c in password):
        problems.append("letras maiúsculas e minúsculas")
    if not any(c.isdigit() for c in password):
        problems.append("pelo menos um algarismo")
    return problems
