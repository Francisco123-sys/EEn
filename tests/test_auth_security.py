import datetime as dt

import pyotp
import pytest

from app import create_app
from app.models import AuditLog, ImmutableRecordError, JournalEntry
from app.utils.export import _safe_cell
from app.utils.money import format_money, to_decimal
from tests.conftest import PASSWORD, line, login, posted_entry


# ---------------------------------------------------------------- autenticação

def test_login_and_logout(client, setup):
    r = login(client, "contabilista@a.test")
    assert r.status_code == 302 and "/dashboard" in r.headers["Location"]
    assert client.get("/dashboard").status_code == 200
    assert client.get("/logout").status_code == 405  # logout só por POST (CSRF)
    client.post("/logout")
    assert client.get("/dashboard").status_code == 302


def test_wrong_password_and_lockout(client, setup, app):
    for _ in range(app.config["LOGIN_MAX_ATTEMPTS"]):
        assert login(client, "contabilista@a.test", "errada").status_code == 401
    # mesmo com a palavra-passe certa fica bloqueado
    assert login(client, "contabilista@a.test").status_code == 429
    assert AuditLog.query.filter_by(action="auth.login_failed").count() == app.config["LOGIN_MAX_ATTEMPTS"]


def test_password_is_hashed(setup):
    assert PASSWORD not in setup["acc"].password_hash and setup["acc"].check_password(PASSWORD)


def test_two_factor_flow(client, setup, db):
    u = setup["acc"]
    u.totp_secret = pyotp.random_base32()
    u.totp_enabled = True
    db.session.commit()
    r = login(client, u.email)
    assert r.headers["Location"].endswith("/login/2fa")
    assert client.get("/dashboard").status_code == 302  # ainda não autenticado
    assert client.post("/login/2fa", data={"code": "000000"}).status_code == 200
    r = client.post("/login/2fa", data={"code": pyotp.TOTP(u.totp_secret).now()})
    assert r.status_code == 302
    assert client.get("/dashboard").status_code == 200


def test_open_redirect_blocked(client, setup):
    r = client.post("/login?next=https://malicioso.example/", data={"email": "contabilista@a.test",
                                                                       "password": PASSWORD})
    assert r.headers["Location"].endswith("/dashboard")


def test_inactive_user_cannot_login(client, setup, db):
    setup["acc"].is_active_flag = False
    db.session.commit()
    assert login(client, "contabilista@a.test").status_code == 401


# ---------------------------------------------------------------- permissões (RBAC)

def test_anonymous_redirected(client, setup):
    assert client.get("/contabilidade/lancamentos").status_code == 302
    assert client.get("/api/dashboard").status_code in (302, 401)


def test_auditor_is_read_only(client, setup, db):
    e = posted_entry(setup["a"], setup["acc"], setup["dir"])
    login(client, "auditor@a.test")
    assert client.get("/contabilidade/lancamentos").status_code == 200
    assert client.get(f"/contabilidade/lancamentos/{e.id}").status_code == 200
    assert client.get("/contabilidade/lancamentos/novo").status_code == 403
    assert client.post(f"/contabilidade/lancamentos/{e.id}/estornar",
                       data={"date": "2026-03-11", "reason": "tentativa indevida de estorno"}).status_code == 403
    assert client.post("/contabilidade/contas/nova", data={"code": "99", "name": "x"}).status_code == 403
    assert db.session.get(JournalEntry, e.id).status == "posted"


def test_external_auditor_cannot_manage_risks(client, setup):
    login(client, "externo@a.test")
    assert client.get("/riscos/").status_code == 200
    assert client.get("/riscos/novo").status_code == 403


def test_director_approves_but_cannot_create(client, setup, db):
    from app.services import accounting as svc
    a = setup["a"]
    e = svc.create_entry(a, setup["acc"], dt.date(2026, 3, 10), "x", [line(a, "12.1", debit=10),
                                                                     line(a, "71", credit=10)])
    svc.submit_entry(e, setup["acc"])
    db.session.commit()
    login(client, "director@a.test")
    assert client.get("/contabilidade/lancamentos/novo").status_code == 403
    assert client.post(f"/contabilidade/lancamentos/{e.id}/aprovar").status_code == 302
    assert db.session.get(JournalEntry, e.id).status == "approved"
    assert client.post(f"/contabilidade/lancamentos/{e.id}/contabilizar").status_code == 403


def test_admin_pages_require_admin(client, setup):
    login(client, "contabilista@a.test")
    for url in ("/administracao/empresas", "/administracao/utilizadores", "/administracao/perfis",
                "/administracao/registo"):
        assert client.get(url).status_code == 403


def test_auditor_roles_cannot_receive_posting_permissions(client, setup):
    from app.models import Permission, Role
    login(client, "admin@sys.test")
    aud = Role.query.filter_by(code="auditor_interno").one()
    create = Permission.query.filter_by(code="accounting.create").one()
    data = {f"role_{r.id}": [str(p.id) for p in r.permissions] for r in Role.query.all()}
    data[f"role_{aud.id}"] = data[f"role_{aud.id}"] + [str(create.id)]
    client.post("/administracao/perfis", data=data)
    assert create not in Role.query.filter_by(code="auditor_interno").one().permissions


# ---------------------------------------------------------------- isolamento entre empresas

def test_company_isolation(client, setup, db):
    from app.services import accounting as svc
    b = setup["b"]
    e_b = svc.create_entry(b, setup["acc_b"], dt.date(2026, 3, 10), "Segredo da empresa B",
                           [line(b, "12.1", debit=5), line(b, "71", credit=5)])
    db.session.commit()
    from tests.conftest import acc
    login(client, "contabilista@a.test")
    assert client.get(f"/contabilidade/lancamentos/{e_b.id}").status_code == 404
    assert client.post(f"/contabilidade/lancamentos/{e_b.id}/eliminar").status_code == 404
    assert client.get(f"/contabilidade/razao?account={acc(b, '12.1').id}").status_code == 404
    assert b"Segredo da empresa B" not in client.get("/contabilidade/lancamentos").data
    assert client.get("/api/pesquisa?q=Segredo").get_json()["results"] == []
    # linhas com conta de outra empresa são rejeitadas
    r = client.post("/contabilidade/lancamentos/novo", data={
        "date": "2026-03-10", "description": "x", "line_account": [acc(b, "12.1").id, acc(setup["a"], "71").id],
        "line_debit": ["5", ""], "line_credit": ["", "5"], "line_description": ["", ""], "line_cost_center": ["", ""]})
    assert r.status_code == 422


# ---------------------------------------------------------------- audit trail, cabeçalhos, utilitários

def test_audit_log_is_immutable(setup, db):
    from app.services.audit_service import log_action
    entry = log_action("test.action", "x", 1, user=setup["acc"], company_id=setup["a"].id, commit=True)
    entry.action = "alterado"
    with pytest.raises(ImmutableRecordError):
        db.session.commit()
    db.session.rollback()
    with pytest.raises(ImmutableRecordError):
        db.session.delete(db.session.get(AuditLog, entry.id))
        db.session.commit()
    db.session.rollback()


def test_operations_are_logged_with_old_and_new_values(setup, db):
    e = posted_entry(setup["a"], setup["acc"], setup["dir"])
    actions = [l.action for l in AuditLog.query.filter_by(entity="journal_entry", entity_id=str(e.id))]
    assert actions == ["entry.create", "entry.submit", "entry.approve", "entry.post"]
    approve = AuditLog.query.filter_by(action="entry.approve").one()
    assert approve.old_values == {"status": "pending"} and approve.new_values == {"status": "approved"}


def test_security_headers_and_health(client):
    r = client.get("/health")
    assert r.get_json() == {"status": "ok", "database": "ok"}
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_csrf_enforced_when_enabled(setup):
    app = create_app("testing")
    app.config["WTF_CSRF_ENABLED"] = True
    with app.app_context():
        from app.extensions import db
        db.create_all()
        r = app.test_client().post("/login", data={"email": "a@b.c", "password": "x"})
        assert r.status_code == 400


def test_money_parsing_and_format():
    assert str(to_decimal("1 234,56")) == "1234.56"
    assert str(to_decimal("1.234,56")) == "1234.56"
    assert str(to_decimal("1,234.56")) == "1234.56"
    assert str(to_decimal("0,005")) == "0.01"
    with pytest.raises(ValueError):
        to_decimal("abc")
    with pytest.raises(TypeError):
        to_decimal(0.1)
    assert format_money(to_decimal("1234567.8")) == "1 234 567,80 MT"
    assert format_money(to_decimal("-5")) == "-5,00 MT"


def test_csv_formula_injection_escaped():
    assert _safe_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert _safe_cell("-123.45") == "-123.45"


def test_logout_with_remember_me_really_ends_session(client, setup):
    from tests.conftest import PASSWORD

    client.post("/login", data={"email": "contabilista@a.test", "password": PASSWORD, "remember": "y"})
    assert client.get_cookie("remember_token") is not None
    client.post("/logout")
    assert client.get_cookie("remember_token") is None
    resp = client.get("/dashboard")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]
