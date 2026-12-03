"""Despesas recorrentes, adiantamentos, empréstimos, devoluções a fornecedor e cópia de segurança."""
import datetime as dt
import gzip
import json
from decimal import Decimal as D

import pytest

from app.models import BankAccount, Employee, Expense, Product, Supplier, Tax
from app.services import accounting as svc
from app.services import commitments as com
from app.services import finance as fin
from app.services import payroll as pay
from app.services import stock
from app.services.accounting import AccountingError
from tests.conftest import acc, login, posted_entry

DAY = dt.date(2026, 3, 10)


def balance(company, code):
    d, c = svc.movements(company.id).get(acc(company, code).id, (D(0), D(0)))
    return d - c


@pytest.fixture()
def base(setup, db):
    a = setup["a"]
    bank = BankAccount(company_id=a.id, name="Banco", kind="bank", account_id=acc(a, "12.1").id)
    supplier = Supplier(company_id=a.id, code="F0001", name="Fornecedor")
    db.session.add_all([bank, supplier])
    db.session.commit()
    posted_entry(a, setup["acc"], setup["dir"], date=dt.date(2026, 1, 5), amount=100000, credit="51")
    return {**setup, "bank": bank, "supplier": supplier}


def test_recurring_generates_each_month_once(base, db):
    a = base["a"]
    com.create_recurring(a, base["acc"], {"description": "Renda", "expense_account_id": acc(a, "62.2").id,
                                          "net": "5000", "start": dt.date(2026, 1, 31), "due_days": 5})
    assert com.generate_recurring(a, dt.date(2026, 3, 31)) == 3
    assert com.generate_recurring(a, dt.date(2026, 3, 31)) == 0
    dates = [e.date for e in Expense.query.filter_by(company_id=a.id).order_by(Expense.date)]
    assert dates == [dt.date(2026, 1, 31), dt.date(2026, 2, 28), dt.date(2026, 3, 31)]
    assert all(e.status == "draft" for e in Expense.query.filter_by(company_id=a.id))


def test_advance_is_recovered_through_payroll(base, db):
    a, user = base["a"], base["acc"]
    for code, kind, rate, brackets in (("INSS_EMP", "INSS_EMP", D(3), None), ("INSS_ER", "INSS_ER", D(4), None),
                                       ("IRPS", "IRPS", None, [{"up_to": None, "rate": "0"}])):
        db.session.add(Tax(company_id=a.id, code=code, name=code, kind=kind, rate=rate, brackets=brackets,
                           valid_from=dt.date(2020, 1, 1), due_day=20))
    employee = Employee(company_id=a.id, code="E1", name="Pessoa", position="Caixa", hire_date=dt.date(2025, 1, 1),
                        base_salary=D("10000"))
    db.session.add(employee)
    db.session.commit()
    advance = com.grant_advance(a, user, employee.id, DAY, "3000", "2000", base["bank"].id)
    assert balance(a, "47") == D("3000.00")
    for month, expected, left in ((3, "2000.00", "1000.00"), (4, "1000.00", "0.00")):
        p = pay.create_payroll(a, user, 2026, month)
        assert p.items[0].advance_deduction == D(expected)
        assert p.net_total == D("9700.00") - D(expected)
        pay.approve_payroll(p, base["dir"])
        pay.post_payroll(p, user)
        db.session.commit()
        assert advance.outstanding == D(left) == balance(a, "47")


def test_loan_schedule_and_payment(base, db):
    a = base["a"]
    rows = com.schedule(D("12000"), D("12"), 12, DAY)
    assert sum(r[2] for r in rows) == D("12000") and rows[0][3] == D("120.00")
    assert sum(r[2] for r in com.schedule(D("100"), D(0), 3, DAY)) == D("100")
    loan = com.create_loan(a, base["acc"], {"lender": "Banco X", "date": DAY, "principal": "12000",
                                            "annual_rate": "12", "months": 12, "bank_account_id": base["bank"].id})
    item = com.pay_installment(loan, base["acc"], base["bank"].id, dt.date(2026, 4, 10))
    db.session.commit()
    assert -balance(a, "43") == loan.outstanding == D("12000") - item.principal
    assert balance(a, "68") == D("120.00")


def test_return_to_supplier_reduces_debt_and_stock(base, db):
    a, user = base["a"], base["acc"]
    product = Product(company_id=a.id, sku="P1", name="Produto")
    db.session.add(product)
    db.session.commit()
    expense = stock.save_purchase(a, user, None, {"supplier_id": base["supplier"].id, "date": DAY, "due_date": DAY,
                                                  "description": "Compra", "tax_amount": "16"},
                                  [(product, D(10), D(10), D("100.00"))])
    fin.submit_expense(expense, user)
    fin.approve_expense(expense, base["dir"])
    com.return_to_supplier(expense, user, DAY, {product.id: "4"}, "Mercadoria danificada")
    db.session.commit()
    assert product.quantity == 6 and expense.balance == D("69.60") and expense.status == "partial"
    assert balance(a, "26") == product.stock_value == D("60.00")
    assert -balance(a, "42.1") == D("69.60") and balance(a, "44.3") == D("9.60")
    with pytest.raises(AccountingError, match="superior"):
        com.return_to_supplier(expense, user, DAY, {product.id: "7"}, "Demasiado")
    com.return_to_supplier(expense, user, DAY, {product.id: "6"}, "Resto da encomenda")
    db.session.commit()
    assert expense.status == "paid" and expense.balance == 0 and balance(a, "44.3") == 0


def test_pages_backup_and_isolation(base, client):
    a = base["a"]
    loan = com.create_loan(a, base["acc"], {"lender": "Banco X", "date": DAY, "principal": "1000",
                                            "annual_rate": "0", "months": 2, "bank_account_id": base["bank"].id})
    from app.extensions import db
    db.session.commit()
    login(client, "contabilista@a.test")
    for url in ("/financas/recorrentes", "/salarios/adiantamentos", "/financas/emprestimos",
                f"/financas/emprestimos/{loan.id}"):
        assert client.get(url).status_code == 200, url
    r = client.post("/configuracoes/copia-seguranca")
    assert r.status_code == 200
    data = json.loads(gzip.decompress(r.data))["tables"]
    assert [c["nuit"] for c in data["companies"]] == [a.nuit]
    assert data["loan_installments"] and data["journal_entry_lines"]
    assert all("password_hash" not in u for u in data["users"])
    assert all(u["company_id"] == a.id for u in data["users"])
    client.post("/logout")
    login(client, "contabilista@b.test")
    assert client.get(f"/financas/emprestimos/{loan.id}").status_code == 404
