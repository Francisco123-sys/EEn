"""Opções de selecção (sempre limitadas à empresa activa)."""
from flask import g

from app.models import (Account, BankAccount, Client, CostCenter, Department, Risk, Supplier, Tax, User)
from app.utils.security import scoped

NONE = (None, "—")


def accounts(types=None, categories=None, posting=True, optional=False):
    q = scoped(Account).filter(Account.is_active.is_(True))
    if posting:
        q = q.filter(Account.allows_posting.is_(True))
    if types:
        q = q.filter(Account.type.in_(types))
    if categories:
        q = q.filter(Account.category.in_(categories))
    out = [(a.id, f"{a.code} — {a.name}") for a in q.order_by(Account.code)]
    return ([NONE] if optional else []) + out


def cost_centers(optional=True):
    return ([NONE] if optional else []) + [(c.id, f"{c.code} — {c.name}")
                                           for c in scoped(CostCenter).filter_by(is_active=True).order_by(CostCenter.code)]


def departments(optional=True):
    return ([NONE] if optional else []) + [(d.id, d.name)
                                           for d in scoped(Department).filter_by(is_active=True).order_by(Department.name)]


def suppliers(optional=True):
    return ([NONE] if optional else []) + [(s.id, f"{s.name} ({s.code})")
                                           for s in scoped(Supplier).filter_by(is_active=True).order_by(Supplier.name)]


def clients(optional=True):
    return ([NONE] if optional else []) + [(c.id, f"{c.name} ({c.code})")
                                           for c in scoped(Client).filter_by(is_active=True).order_by(Client.name)]


def bank_accounts():
    return [(b.id, f"{b.name} ({b.kind_label})") for b in scoped(BankAccount).filter_by(is_active=True).order_by(BankAccount.name)]


def company_users(optional=False, permission=None):
    users = User.query.filter(((User.company_id == g.company.id) | (User.company_id.is_(None))),
                              User.is_active_flag.is_(True)).order_by(User.name).all()
    if permission:
        users = [u for u in users if u.can(permission)]
    return ([NONE] if optional else []) + [(u.id, f"{u.name} ({u.role_names})") for u in users]


def taxes(kinds=None):
    q = scoped(Tax).filter_by(is_active=True)
    if kinds:
        q = q.filter(Tax.kind.in_(kinds))
    return [(t.id, f"{t.name}" + ("" if t.is_validated else " [não validado]")) for t in q.order_by(Tax.name)]


def risks(optional=True):
    return ([NONE] if optional else []) + [(r.id, f"{r.code} — {r.title}") for r in scoped(Risk).order_by(Risk.code)]
