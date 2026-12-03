import datetime as dt
from decimal import Decimal

import pytest

from app import create_app
from app.extensions import db as _db
from app.models import Company, Role, User
from app.services import accounting as svc
from app.services.chart_of_accounts import install_chart
from app.services.permissions import sync_roles

PASSWORD = "Segura-Teste-123"


@pytest.fixture()
def app():
    app = create_app("testing")
    with app.app_context():
        _db.create_all()
        sync_roles()
        yield app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def db(app):
    return _db


def make_company(name="Empresa A", nuit="100000001"):
    c = Company(name=name, nuit=nuit)
    _db.session.add(c)
    _db.session.flush()
    install_chart(c.id)
    _db.session.commit()
    return c


def make_user(email, role, company=None, password=PASSWORD):
    u = User(name=email.split("@")[0].title(), email=email, company_id=company.id if company else None)
    u.set_password(password)
    u.roles = [Role.query.filter_by(code=role).one()]
    _db.session.add(u)
    _db.session.commit()
    return u


def login(client, email, password=PASSWORD):
    return client.post("/login", data={"email": email, "password": password}, follow_redirects=False)


def acc(company, code):
    from app.models import Account
    return Account.query.filter_by(company_id=company.id, code=code).one()


def line(company, code, debit=0, credit=0):
    return svc.LineInput(account_id=acc(company, code).id, debit=Decimal(debit).quantize(Decimal("0.01")),
                         credit=Decimal(credit).quantize(Decimal("0.01")))


@pytest.fixture()
def setup(app):
    """Empresa A com contabilista e director; empresa B com contabilista."""
    a = make_company("Empresa A", "100000001")
    b = make_company("Empresa B", "100000002")
    users = {
        "acc": make_user("contabilista@a.test", "contabilista", a),
        "dir": make_user("director@a.test", "director", a),
        "aud": make_user("auditor@a.test", "auditor_interno", a),
        "ext": make_user("externo@a.test", "auditor_externo", a),
        "acc_b": make_user("contabilista@b.test", "contabilista", b),
        "admin": make_user("admin@sys.test", "superadmin", None),
    }
    return {"a": a, "b": b, **users}


def posted_entry(company, creator, approver, date=None, amount=1000, debit="12.1", credit="71"):
    date = date or dt.date(2026, 3, 10)
    e = svc.create_entry(company, creator, date, "Teste", [line(company, debit, debit=amount),
                                                          line(company, credit, credit=amount)], "DOC-1")
    svc.submit_entry(e, creator)
    svc.approve_entry(e, approver)
    svc.post_entry(e, creator)
    _db.session.commit()
    return e
