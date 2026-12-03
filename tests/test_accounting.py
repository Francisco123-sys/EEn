import datetime as dt
from decimal import Decimal

import pytest

from app.models import JournalEntry, Notification
from app.services import accounting as svc
from tests.conftest import acc as acc_of, line, posted_entry

D = dt.date(2026, 3, 10)


def test_unbalanced_entry_is_rejected(setup):
    a, u = setup["a"], setup["acc"]
    with pytest.raises(svc.AccountingError, match="desequilibrado"):
        svc.create_entry(a, u, D, "x", [line(a, "12.1", debit=100), line(a, "71", credit="99.99")])


def test_entry_needs_two_lines_and_one_side_per_line(setup):
    a, u = setup["a"], setup["acc"]
    with pytest.raises(svc.AccountingError, match="duas linhas"):
        svc.create_entry(a, u, D, "x", [line(a, "12.1", debit=100)])
    bad = line(a, "12.1", debit=100)
    bad.credit = Decimal("100.00")
    with pytest.raises(svc.AccountingError, match="OU a crédito"):
        svc.create_entry(a, u, D, "x", [bad, line(a, "71", credit=100)])


def test_aggregate_and_foreign_accounts_rejected(setup):
    a, b, u = setup["a"], setup["b"], setup["acc"]
    with pytest.raises(svc.AccountingError, match="agregação"):
        svc.create_entry(a, u, D, "x", [line(a, "12", debit=100), line(a, "71", credit=100)])
    with pytest.raises(svc.AccountingError, match="inexistente"):
        svc.create_entry(a, u, D, "x", [line(b, "12.1", debit=100), line(a, "71", credit=100)])


def test_full_workflow_and_segregation(setup, db):
    a, acc, director = setup["a"], setup["acc"], setup["dir"]
    e = svc.create_entry(a, acc, D, "Venda", [line(a, "41.1", debit=500), line(a, "71", credit=500)])
    assert e.status == "draft" and e.reference == "LC-2026-00001"
    svc.submit_entry(e, acc)
    with pytest.raises(svc.AccountingError, match="Segregação"):
        svc.approve_entry(e, acc)  # o próprio autor não aprova
    with pytest.raises(svc.AccountingError):
        svc.post_entry(e, acc)  # ainda não aprovado
    svc.approve_entry(e, director)
    svc.post_entry(e, acc)
    db.session.commit()
    assert e.status == "posted" and e.approved_by_id == director.id
    # notificações geradas para o director (submissão) e o autor (aprovação)
    assert Notification.query.filter_by(user_id=director.id).count() == 1
    assert Notification.query.filter_by(user_id=acc.id).count() == 1


def test_reference_sequence(setup, db):
    a, u = setup["a"], setup["acc"]
    refs = [svc.create_entry(a, u, D, f"x{i}", [line(a, "12.1", debit=1), line(a, "71", credit=1)]).reference
            for i in range(3)]
    assert refs == ["LC-2026-00001", "LC-2026-00002", "LC-2026-00003"]


def test_posted_entry_cannot_be_deleted_or_edited(setup, db):
    e = posted_entry(setup["a"], setup["acc"], setup["dir"])
    with pytest.raises(svc.AccountingError, match="estorno"):
        svc.delete_entry(e, setup["acc"])
    with pytest.raises(svc.AccountingError, match="rascunho"):
        svc.update_entry(e, setup["acc"], D, "x", [])


def test_reversal_mirrors_lines_and_nets_to_zero(setup, db):
    a = setup["a"]
    e = posted_entry(a, setup["acc"], setup["dir"], amount=750)
    with pytest.raises(svc.AccountingError, match="justificação"):
        svc.reverse_entry(e, setup["acc"], D, "curto")
    rev = svc.reverse_entry(e, setup["acc"], dt.date(2026, 3, 11), "Lançamento em duplicado por engano")
    db.session.commit()
    assert e.status == "reversed" and rev.status == "posted" and rev.reversal_of_id == e.id
    assert rev.reference.startswith("EST-2026-")
    assert [(l.debit, l.credit) for l in rev.lines] == [(l.credit, l.debit) for l in e.lines]
    moves = svc.movements(a.id)
    for d, c in moves.values():
        assert d == c  # efeito líquido nulo
    with pytest.raises(svc.AccountingError):
        svc.reverse_entry(e, setup["acc"], D, "Segundo estorno não permitido")


def test_closed_period_blocks_changes(setup, db):
    a, acc, director = setup["a"], setup["acc"], setup["dir"]
    pending = svc.create_entry(a, acc, D, "p", [line(a, "12.1", debit=1), line(a, "71", credit=1)])
    svc.submit_entry(pending, acc)
    db.session.commit()
    period = svc.get_period(a, D)
    with pytest.raises(svc.AccountingError, match="por contabilizar"):
        svc.close_period(period, acc)
    svc.approve_entry(pending, director)
    svc.post_entry(pending, acc)
    svc.close_period(period, acc)
    db.session.commit()
    with pytest.raises(svc.AccountingError, match="encerrado"):
        svc.create_entry(a, acc, D, "x", [line(a, "12.1", debit=1), line(a, "71", credit=1)])
    with pytest.raises(svc.AccountingError, match="encerrado"):
        svc.reverse_entry(pending, acc, D, "Estorno dentro do período fechado")
    with pytest.raises(svc.AccountingError, match="justificação"):
        svc.reopen_period(period, acc, "")
    svc.reopen_period(period, acc, "Correcção autorizada pela direcção")
    db.session.commit()
    assert not period.is_closed


def test_trial_balance_and_accounting_equation(setup, db):
    a, acc, director = setup["a"], setup["acc"], setup["dir"]
    posted_entry(a, acc, director, amount=10000, debit="12.1", credit="51")          # capital
    posted_entry(a, acc, director, amount=3000, debit="41.1", credit="71")           # venda
    posted_entry(a, acc, director, amount=1200, debit="62.2", credit="12.1")         # renda
    posted_entry(a, acc, director, amount=500, debit="26", credit="42.1")            # compra a crédito
    rows, totals = svc.trial_balance(a.id, dt.date(2026, 1, 1), dt.date(2026, 12, 31))
    assert totals.debit == totals.credit == Decimal("14700.00")
    by_code = {r.account.code: r for r in rows}
    assert by_code["12"].debit == Decimal("10000.00")  # agregação soma subcontas
    assert by_code["1"].closing == Decimal("8800.00")
    s = svc.financial_summary(a.id, dt.date(2026, 1, 1), dt.date(2026, 12, 31))
    assert s["revenue"] == Decimal("3000.00") and s["expense"] == Decimal("1200.00")
    assert s["net_result"] == Decimal("1800.00")
    assert s["cash"] == Decimal("8800.00")
    assert s["receivables"] == Decimal("3000.00") and s["payables"] == Decimal("500.00")
    assert s["balance_check"] == Decimal("0.00")
    assert s["assets"] == s["liabilities"] + s["equity"]


def test_ledger_running_balance(setup, db):
    a, acc, director = setup["a"], setup["acc"], setup["dir"]
    posted_entry(a, acc, director, dt.date(2026, 2, 1), 1000, "12.1", "51")
    posted_entry(a, acc, director, dt.date(2026, 3, 1), 300, "62.2", "12.1")
    opening, rows, d, c, closing = svc.ledger(acc_of(a, "12.1"), dt.date(2026, 3, 1), dt.date(2026, 3, 31))
    assert opening == Decimal("1000.00") and closing == Decimal("700.00") and c == Decimal("300.00")


def test_drafts_do_not_affect_balances(setup, db):
    a, acc = setup["a"], setup["acc"]
    svc.create_entry(a, acc, D, "rascunho", [line(a, "12.1", debit=999), line(a, "71", credit=999)])
    db.session.commit()
    assert svc.movements(a.id) == {}


def test_entry_http_flow(client, setup, db):
    from tests.conftest import acc as get_acc, login
    a = setup["a"]
    login(client, "contabilista@a.test")
    form = {"date": "2026-03-10", "description": "Venda balcão", "document_ref": "FT-1", "action": "submit",
            "line_account": [get_acc(a, "11").id, get_acc(a, "71").id], "line_debit": ["1 250,50", ""],
            "line_credit": ["", "1250.50"], "line_description": ["", ""], "line_cost_center": ["", ""]}
    r = client.post("/contabilidade/lancamentos/novo", data=form)
    assert r.status_code == 302
    e = JournalEntry.query.one()
    assert e.status == "pending" and e.total_debit == Decimal("1250.50")
    # desequilibrado via HTTP -> 422 e nada gravado
    form["line_credit"] = ["", "1000"]
    assert client.post("/contabilidade/lancamentos/novo", data=form).status_code == 422
    assert JournalEntry.query.count() == 1
