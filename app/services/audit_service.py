"""Registo de actividades (audit trail)."""
import datetime as dt
from decimal import Decimal

from flask import g, has_request_context, request
from flask_login import current_user

from app.extensions import db
from app.models import AuditLog


def _jsonable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def snapshot(obj, fields):
    return {f: _jsonable(getattr(obj, f, None)) for f in fields}


def log_action(action, entity=None, entity_id=None, old=None, new=None, result="success",
               details=None, user=None, company_id=None, commit=False):
    """Acrescenta um registo ao audit trail. Por omissão participa na transacção corrente,
    para que a operação e o seu registo sejam gravados (ou revertidos) em conjunto."""
    if user is None and has_request_context() and current_user.is_authenticated:
        user = current_user
    if company_id is None and has_request_context():
        company = g.get("company")
        company_id = company.id if company else None
    entry = AuditLog(
        company_id=company_id,
        user_id=user.id if user else None,
        user_email=user.email if user else None,
        action=action,
        entity=entity,
        entity_id=str(entity_id) if entity_id is not None else None,
        old_values=_jsonable(old),
        new_values=_jsonable(new),
        result=result,
        details=(details or "")[:500] or None,
        ip_address=request.remote_addr if has_request_context() else None,
    )
    db.session.add(entry)
    if commit:
        db.session.commit()
    return entry
