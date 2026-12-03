"""Stock: custo médio, integração com vendas, compras, devoluções, anulações e inventário."""
import datetime as dt
from decimal import Decimal as D

import pytest

from app.models import Client, Product, StockMovement, Supplier
from app.services import accounting as svc
from app.services import finance as fin
from app.services import stock
from app.services.accounting import AccountingError
from tests.conftest import acc, login

DAY = dt.date(2026, 3, 10)


@pytest.fixture()
def shop(setup, db):
    a = setup["a"]
    client = Client(company_id=a.id, code="C0001", name="Cliente")
    supplier = Supplier(company_id=a.id, code="F0001", name="Fornecedor")
    product = Product(company_id=a.id, sku="P1", name="Produto", sale_price=D("20"), min_stock=D("2"))
    db.session.add_all([client, supplier, product])
    db.session.commit()
    return {**setup, "client": client, "supplier": supplier, "product": product}


def balance(company, code):
    d, c = svc.movements(company.id).get(acc(company, code).id, (D(0), D(0)))
    return d - c


def buy(shop, db, qty, cost):
    header = {"supplier_id": shop["supplier"].id, "date": DAY, "due_date": DAY, "description": "Compra",
              "tax_amount": 0}
    lines = [(shop["product"], D(qty), D(cost), (D(qty) * D(cost)).quantize(D("0.01")))]
    expense = stock.save_purchase(shop["a"], shop["acc"], None, header, lines)
    fin.submit_expense(expense, shop["acc"])
    before = shop["product"].quantity
    assert before == shop["product"].quantity  # submeter não movimenta stock
    fin.approve_expense(expense, shop["dir"])
    db.session.commit()
    return expense


def sell(shop, db, qty, doc="FT", related=None, price="20"):
    items = [{"description": "Produto", "quantity": D(qty), "unit_price": D(price), "discount_pct": D(0),
              "tax_id": None, "revenue_account_id": None, "product_id": shop["product"].id}]
    inv = fin.save_invoice(shop["a"], shop["acc"], None, shop["client"].id, doc, DAY, DAY, items,
                           related_invoice_id=related)
    fin.issue_invoice(inv, shop["acc"])
    db.session.commit()
    return inv


def test_purchase_enters_stock_with_average_cost(shop, db):
    buy(shop, db, "10", "10")
    buy(shop, db, "10", "13")
    p = shop["product"]
    assert (p.quantity, p.stock_value, p.average_cost) == (D("20"), D("230.00"), D("11.50"))
    assert balance(shop["a"], "26") == D("230.00")


def test_sale_return_and_cancel_keep_stock_equal_to_ledger(shop, db):
    buy(shop, db, "3", "10")
    buy(shop, db, "3", "10.01")  # força arredondamentos
    p, a = shop["product"], shop["a"]
    inv = sell(shop, db, "4")
    assert p.quantity == 2 and balance(a, "26") == p.stock_value
    assert balance(a, "61") == D("60.03") - p.stock_value
    sell(shop, db, "1", "NC", inv.id)
    assert p.quantity == 3 and balance(a, "26") == p.stock_value
    with pytest.raises(AccountingError, match="superior ao vendido"):
        sell(shop, db, "4", "NC", inv.id, price="1")
    db.session.rollback()
    other = sell(shop, db, "3")
    assert p.quantity == 0 and p.stock_value == 0 and balance(a, "26") == 0
    fin.cancel_invoice(other, shop["admin"], "Erro na emissão do documento", DAY)
    db.session.commit()
    assert p.quantity == 3 and balance(a, "26") == p.stock_value


def test_cannot_sell_more_than_available_and_nothing_is_recorded(shop, db):
    buy(shop, db, "2", "10")
    with pytest.raises(AccountingError, match="Stock insuficiente"):
        sell(shop, db, "3")
    db.session.rollback()
    assert shop["product"].quantity == 2
    assert StockMovement.query.filter_by(kind="sale").count() == 0


def test_opening_damage_and_count(shop, db):
    p, a, user = shop["product"], shop["a"], shop["acc"]
    stock.adjust(a, user, p.id, DAY, "opening", "10", "5")
    stock.adjust(a, user, p.id, DAY, "damage", "2", notes="Embalagem rasgada")
    stock.adjust(a, user, p.id, DAY, "count", "7")
    db.session.commit()
    assert p.quantity == 7 and p.stock_value == D("35.00") == balance(a, "26")
    assert balance(a, "65") == D("15.00") and balance(a, "59") == D("-50.00")
    assert stock.adjust(a, user, p.id, DAY, "count", "7") is None
    with pytest.raises(AccountingError, match="antes de qualquer movimento"):
        stock.adjust(a, user, p.id, DAY, "opening", "1", "5")
    assert not p.is_low
    stock.adjust(a, user, p.id, DAY, "count", "1")
    assert p.is_low


def test_products_are_isolated_between_companies(shop, client):
    p = shop["product"]
    with pytest.raises(AccountingError):
        stock.get_product(shop["b"].id, p.id)
    login(client, "contabilista@b.test")
    assert client.get(f"/stock/produtos/{p.id}").status_code == 404
    assert client.post(f"/stock/produtos/{p.id}/ajustar", data={"kind": "count", "quantity": "9"}).status_code == 404


def test_stock_pages_and_forms(shop, client):
    p = shop["product"]
    login(client, "contabilista@a.test")
    for url in ("/stock/", "/stock/produtos", "/stock/produtos/novo", f"/stock/produtos/{p.id}", "/stock/movimentos",
                "/stock/inventario", "/stock/compras/nova", "/stock/?export=xlsx", "/stock/?export=pdf",
                "/stock/movimentos?export=csv", "/financas/facturas/nova", "/api/pesquisa?q=Produto"):
        assert client.get(url).status_code == 200, url
    r = client.post("/stock/produtos/novo", data={"sku": "P2", "name": "Novo", "unit": "un", "sale_price": "10,50",
                                                  "quantity": "999", "is_active": "y"})
    assert r.status_code == 302
    new = Product.query.filter_by(sku="P2").one()
    assert new.quantity == 0 and new.sale_price == D("10.50")  # a quantidade não é editável
    r = client.post("/stock/compras/nova", data={
        "supplier_id": shop["supplier"].id, "date": "2026-03-10", "due_date": "2026-03-20", "tax_amount": "0",
        "item_product": [str(p.id)], "item_quantity": ["2"], "item_cost": ["7,50"], "action": "submit"})
    assert r.status_code == 302
    assert client.get(r.headers["Location"]).status_code == 200
    bad = client.post("/stock/compras/nova", data={"date": "2026-03-10", "due_date": "2026-03-20"})
    assert bad.status_code == 422
