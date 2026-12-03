"""Testes das fases 3–5: facturação, despesas, tesouraria, fiscal, salários, activos, orçamento,
demonstrações, encerramento, irregularidades, saúde financeira, documentos e auditoria."""
import datetime as dt
import io
from decimal import Decimal

import pytest

from app.models import (Account, Asset, Audit, AuditFinding, AuditReport, AuditWorkpaper, BankAccount,
                        BankTransaction, Budget, BudgetItem, Client, Document, Employee, Expense, Invoice,
                        Irregularity, JournalEntry, Payroll, Supplier, Tax, TaxObligation, utcnow)
from app.services import accounting as acc
from app.services import assets as asset_svc
from app.services import audit_work
from app.services import finance as fin
from app.services import health
from app.services import payroll as pay
from app.services import statements as st
from app.services import tax as tax_svc
from app.services import treasury as tre
from app.services.accounting import AccountingError
from app.services.irregularities import run_detection
from tests.conftest import acc as account, login, make_user

D = Decimal
M3 = dt.date(2026, 3, 10)


@pytest.fixture()
def ctx(setup, db):
    a = setup["a"]
    tax_svc.install_reference_taxes(a, dt.date(2020, 1, 1))
    bank = BankAccount(company_id=a.id, name="Banco", account_id=account(a, "12.1").id)
    cash = BankAccount(company_id=a.id, name="Caixa", kind="cash", account_id=account(a, "11").id)
    client = Client(company_id=a.id, code="C0001", name="Cliente Teste", nuit="999000001", credit_limit=D(0))
    supplier = Supplier(company_id=a.id, code="F0001", name="Fornecedor Teste")
    db.session.add_all([bank, cash, client, supplier])
    db.session.flush()
    # capital inicial no banco
    e = acc.create_entry(a, setup["acc"], dt.date(2026, 1, 2), "Capital",
                         [acc.L(account(a, "12.1"), debit=1_000_000), acc.L(account(a, "51"), credit=1_000_000)], "ACTA")
    acc.submit_entry(e, setup["acc"]); acc.approve_entry(e, setup["dir"]); acc.post_entry(e, setup["acc"])
    db.session.commit()
    iva = Tax.query.filter_by(company_id=a.id, code="IVA").one()
    return {**setup, "bank": bank, "cash": cash, "client": client, "supplier": supplier, "iva": iva}


def _invoice(c, items=None, doc_type="FT", related=None, date=M3):
    items = items or [{"description": "Produto", "quantity": D(10), "unit_price": D("1000.00"), "discount_pct": D(10),
                       "tax_id": c["iva"].id, "revenue_account_id": None}]
    return fin.save_invoice(c["a"], c["acc"], None, c["client"].id, doc_type, date, date + dt.timedelta(days=30),
                            items, related_invoice_id=related)


# ---------------------------------------------------------------- facturação

def test_invoice_totals_issue_and_posting(ctx, db):
    inv = _invoice(ctx)
    assert (inv.subtotal, inv.discount_total, inv.tax_total, inv.total) == (D("10000.00"), D("1000.00"), D("1440.00"), D("10440.00"))
    assert inv.number is None and inv.entry_id is None
    fin.issue_invoice(inv, ctx["acc"])
    db.session.commit()
    assert inv.number == "FT 2026/0001" and inv.status == "issued"
    e = inv.entry
    assert e.status == "posted" and e.is_balanced and e.source_type == "invoice"
    by = {l.account.code: (l.debit, l.credit) for l in e.lines}
    assert by["41.1"] == (D("10440.00"), 0) and by["71"] == (0, D("9000.00")) and by["44.4"] == (0, D("1440.00"))
    with pytest.raises(AccountingError, match="já foi emitido"):
        fin.issue_invoice(inv, ctx["acc"])
    with pytest.raises(AccountingError, match="duplicado"):
        acc.auto_post(ctx["a"], ctx["acc"], M3, "x", [], "invoice", inv.id)
    with pytest.raises(AccountingError, match="módulo"):  # não se estorna à mão um lançamento de origem
        acc.reverse_entry(e, ctx["acc"], M3, "Tentativa de estorno manual")


def test_partial_payment_credit_note_and_cancel_rules(ctx, db):
    inv = _invoice(ctx)
    fin.issue_invoice(inv, ctx["acc"])
    with pytest.raises(AccountingError, match="excede"):
        fin.register_payment(ctx["a"], ctx["acc"], "in", M3, "20000", "mpesa", ctx["bank"].id, invoice_id=inv.id)
    p = fin.register_payment(ctx["a"], ctx["acc"], "in", M3, "4000,00", "mpesa", ctx["bank"].id, invoice_id=inv.id)
    assert inv.status == "partial" and inv.balance == D("6440.00") and p.number == "RC 2026/0001"
    with pytest.raises(AccountingError, match="nota de crédito"):
        fin.cancel_invoice(inv, ctx["acc"], "Motivo suficientemente longo", M3)
    nc = _invoice(ctx, [{"description": "Devolução", "quantity": D(1), "unit_price": D("1000.00"), "discount_pct": D(0),
                         "tax_id": ctx["iva"].id, "revenue_account_id": None}], "NC", inv.id)
    fin.issue_invoice(nc, ctx["acc"])
    assert nc.number == "NC 2026/0001" and inv.credited_amount == D("1160.00") and inv.balance == D("5280.00")
    fin.register_payment(ctx["a"], ctx["acc"], "in", M3, inv.balance, "transfer", ctx["bank"].id, invoice_id=inv.id)
    assert inv.status == "paid" and inv.balance == 0
    db.session.commit()
    # recebível totalmente liquidado na contabilidade
    d, c = acc.movements(ctx["a"].id)[account(ctx["a"], "41.1").id]
    assert d == c


def test_cancel_invoice_reverses_entry_and_proforma_has_no_entry(ctx, db):
    inv = _invoice(ctx)
    fin.issue_invoice(inv, ctx["acc"])
    fin.cancel_invoice(inv, ctx["acc"], "Emitida ao cliente errado", M3)
    assert inv.status == "cancelled" and inv.entry.status == "reversed"
    pf = _invoice(ctx, doc_type="FP")
    fin.issue_invoice(pf, ctx["acc"])
    assert pf.entry_id is None and pf.number.startswith("FP ")
    ft = fin.proforma_to_invoice(pf, ctx["acc"])
    assert ft.doc_type == "FT" and ft.status == "draft" and ft.total == pf.total


def test_credit_limit_warning(ctx, db):
    ctx["client"].credit_limit = D("5000.00")
    inv = _invoice(ctx)
    warnings = fin.issue_invoice(inv, ctx["acc"])
    assert warnings and "limite de crédito" in warnings[0]


# ---------------------------------------------------------------- despesas com aprovação multi-nível

def _expense(c, net="300000"):
    return fin.save_expense(c["a"], c["acc"], None, {
        "supplier_id": c["supplier"].id, "supplier_doc": "FX-1", "date": M3, "due_date": M3 + dt.timedelta(days=30),
        "description": "Compra", "expense_account_id": account(c["a"], "61").id, "cost_center_id": None,
        "net": net, "tax_amount": "0"})


def test_two_level_expense_approval_and_payment(ctx, db):
    second = make_user("gestor@a.test", "director", ctx["a"])
    e = _expense(ctx)
    fin.submit_expense(e, ctx["acc"])
    assert e.required_approvals == 2
    with pytest.raises(AccountingError, match="Segregação"):
        fin.approve_expense(e, ctx["acc"])
    fin.approve_expense(e, ctx["dir"])
    assert e.status == "pending" and e.entry_id is None
    with pytest.raises(AccountingError, match="outro aprovador"):
        fin.approve_expense(e, ctx["dir"])
    with pytest.raises(AccountingError, match="aprovadas"):
        fin.register_payment(ctx["a"], ctx["acc"], "out", M3, "1", "transfer", ctx["bank"].id, expense_id=e.id)
    fin.approve_expense(e, second)
    assert e.status == "approved" and e.entry.is_balanced
    fin.register_payment(ctx["a"], ctx["acc"], "out", M3, e.total, "transfer", ctx["bank"].id, expense_id=e.id)
    assert e.status == "paid"
    small = _expense(ctx, "5000")
    fin.submit_expense(small, ctx["acc"])
    assert small.required_approvals == 1


def test_budget_warning_on_expense(ctx, db):
    b = Budget(company_id=ctx["a"].id, year=2026, name="O", created_by_id=ctx["acc"].id, status="approved")
    db.session.add(b)
    db.session.flush()
    db.session.add(BudgetItem(budget_id=b.id, account_id=account(ctx["a"], "61").id, amount=D("1000")))
    db.session.flush()
    e = _expense(ctx, "5000")
    fin.submit_expense(e, ctx["acc"])
    assert "Excede o orçamento" in e.budget_warning


# ---------------------------------------------------------------- tesouraria

def test_statement_import_dedupe_automatch_and_reconcile(ctx, db):
    inv = _invoice(ctx)
    fin.issue_invoice(inv, ctx["acc"])
    fin.register_payment(ctx["a"], ctx["acc"], "in", M3, inv.total, "transfer", ctx["bank"].id, invoice_id=inv.id,
                         reference="TRX-1")
    csv_text = ("data;descricao;valor;referencia\n10/03/2026;Recebimento cliente;10 440,00;TRX-1\n"
                "11/03/2026;Comissão bancária;-150,00;COM\n")
    created, skipped, errors = tre.import_statement(ctx["bank"], csv_text)
    assert (created, skipped, errors) == (2, 0, [])
    assert tre.import_statement(ctx["bank"], csv_text)[:2] == (0, 2)
    assert tre.auto_match(ctx["bank"], ctx["acc"]) == 1
    book = tre.book_balance(ctx["bank"], dt.date(2026, 3, 31))
    rec = tre.reconcile(ctx["bank"], ctx["acc"], dt.date(2026, 3, 31), book + D("1000000") * 0 - D("150.00") +
                        0, None)
    # extracto = contabilidade − capital não importado (ainda não no extracto) + comissão por lançar
    assert rec.unreconciled_bank == D("-150.00")
    assert rec.difference == (book - D("150.00")) - (book - rec.unreconciled_book + rec.unreconciled_bank)


def test_transfer_and_cash_closing(ctx, db):
    with pytest.raises(AccountingError, match="insuficiente"):
        tre.transfer(ctx["a"], ctx["acc"], ctx["cash"], ctx["bank"], "10", M3, None)
    tre.transfer(ctx["a"], ctx["acc"], ctx["bank"], ctx["cash"], "5000", M3, "Fundo de caixa")
    assert tre.book_balance(ctx["cash"]) == D("5000.00")
    c = tre.close_cash(ctx["cash"], ctx["acc"], M3, "4800", None)
    assert c.difference == D("-200.00")
    with pytest.raises(AccountingError, match="Já existe"):
        tre.close_cash(ctx["cash"], ctx["acc"], M3, "4800", None)


# ---------------------------------------------------------------- fiscal

def test_progressive_brackets():
    br = [{"up_to": "20000", "rate": "0"}, {"up_to": "50000", "rate": "10"}, {"up_to": None, "rate": "20"}]
    assert tax_svc.progressive(D("15000"), br) == 0
    assert tax_svc.progressive(D("30000"), br) == D("1000.00")
    assert tax_svc.progressive(D("60000"), br) == D("5000.00")


def test_vat_settlement_and_payment(ctx, db):
    inv = _invoice(ctx)  # IVA liquidado 1 440
    fin.issue_invoice(inv, ctx["acc"])
    e = fin.save_expense(ctx["a"], ctx["acc"], None, {
        "supplier_id": ctx["supplier"].id, "supplier_doc": "X", "date": M3, "due_date": M3, "description": "Compra",
        "expense_account_id": account(ctx["a"], "61").id, "cost_center_id": None, "net": "2500", "tax_amount": "400"})
    fin.submit_expense(e, ctx["acc"]); fin.approve_expense(e, ctx["dir"])
    assert tax_svc.vat_figures(ctx["a"].id, 2026, 3) == (D("1440.00"), D("400.00"), D("1040.00"))
    entry, ob, validated = tax_svc.settle_vat(ctx["a"], ctx["acc"], 2026, 3)
    assert not validated and ob.amount == D("1040.00") and ob.due_date == dt.date(2026, 4, 30)
    # o próprio apuramento não altera os valores do período
    assert tax_svc.vat_figures(ctx["a"].id, 2026, 3)[2] == D("1040.00")
    with pytest.raises(AccountingError, match="duplicado"):
        tax_svc.settle_vat(ctx["a"], ctx["acc"], 2026, 3)
    tax_svc.pay_obligation(ob, ctx["acc"], ctx["bank"], dt.date(2026, 4, 20))
    assert ob.status == "paid" and not ob.paid_late
    d, c = acc.movements(ctx["a"].id)[account(ctx["a"], "44.6").id]
    assert d == c == D("1040.00")


def test_missing_tax_raises(setup, db):
    with pytest.raises(AccountingError, match="Configure"):
        tax_svc.require_tax(setup["a"].id, "IVA", M3)


# ---------------------------------------------------------------- salários

def test_payroll_calculation_posting_and_payment(ctx, db):
    a = ctx["a"]
    db.session.add(Employee(company_id=a.id, code="E1", name="Teste", position="Técnico", hire_date=dt.date(2025, 1, 1),
                            base_salary=D("44000.00"), allowances=D("0")))
    db.session.flush()
    p = pay.create_payroll(a, ctx["acc"], 2026, 3)
    it = p.items[0]
    it.overtime_hours, it.absence_days = D("8"), D("1")
    pay.calculate(p)
    # diário 2000; hora 250; extra 8×250×1,5 = 3000; falta 2000
    assert (it.overtime_amount, it.absence_deduction, it.gross) == (D("3000.00"), D("2000.00"), D("45000.00"))
    assert it.inss_employee == D("1350.00") and it.inss_employer == D("1800.00")
    # IRPS sobre 43 650 com os escalões de referência: (35000−20250)×10% + (43650−35000)×15%
    assert it.irps == D("1475.00") + D("1297.50")
    assert it.net == it.gross - it.inss_employee - it.irps
    assert p.calc_warnings  # taxas não validadas são assinaladas
    with pytest.raises(AccountingError, match="Segregação"):
        pay.approve_payroll(p, ctx["acc"])
    pay.approve_payroll(p, ctx["dir"])
    entry = pay.post_payroll(p, ctx["acc"])
    assert entry.is_balanced and p.status == "posted"
    obs = TaxObligation.query.filter_by(source_type="payroll", source_id=p.id).all()
    assert {o.tax.kind for o in obs} == {"IRPS", "INSS_EMP"}
    assert sum(o.amount for o in obs) == it.irps + it.inss_employee + it.inss_employer
    pay.pay_salaries(p, ctx["acc"], ctx["bank"], dt.date(2026, 3, 31))
    assert p.status == "paid"
    with pytest.raises(AccountingError, match="Já existe"):
        pay.create_payroll(a, ctx["acc"], 2026, 3)


# ---------------------------------------------------------------- activos

def test_depreciation_straight_line_catch_up_and_no_duplicates(ctx, db):
    a = ctx["a"]
    asset = Asset(company_id=a.id, code="A1", name="PC", category="Computadores", acquisition_date=dt.date(2026, 1, 15),
                  acquisition_value=D("36000"), useful_life_months=36, residual_value=D("0"))
    db.session.add(asset)
    db.session.flush()
    entry, n, total = asset_svc.run_depreciation(a, ctx["acc"], 2026, 3)  # Jan–Mar recuperados
    assert n == 3 and total == D("3000.00") and entry.is_balanced
    assert asset.net_book_value == D("33000.00")
    with pytest.raises(AccountingError):
        asset_svc.run_depreciation(a, ctx["acc"], 2026, 3)
    sched = asset_svc.schedule(asset)
    assert len(sched) == 36 and sched[-1][4] == 0


def test_declining_balance_never_below_residual(ctx, db):
    asset = Asset(company_id=ctx["a"].id, code="A2", name="M", category="Mobiliário", acquisition_date=dt.date(2026, 1, 1),
                  acquisition_value=D("10000"), useful_life_months=12, method="declining", residual_value=D("1000"))
    db.session.add(asset)
    db.session.flush()
    rows = asset_svc.schedule(asset, 200)
    assert rows[-1][4] >= D("1000") and rows[-1][3] <= D("9000")


# ---------------------------------------------------------------- demonstrações e encerramento

def test_statements_and_year_close(ctx, db):
    a = ctx["a"]
    inv = _invoice(ctx)
    fin.issue_invoice(inv, ctx["acc"])
    fin.register_payment(a, ctx["acc"], "in", M3, "5000", "transfer", ctx["bank"].id, invoice_id=inv.id)
    e = _expense(ctx, "2000")
    fin.submit_expense(e, ctx["acc"]); fin.approve_expense(e, ctx["dir"])
    fin.register_payment(a, ctx["acc"], "out", M3, e.total, "transfer", ctx["bank"].id, expense_id=e.id)
    db.session.commit()
    end = dt.date(2026, 12, 31)
    bs = st.balance_sheet(a.id, end)
    assert bs["balanced"] and bs["unclosed_result"] == D("7000.00")
    is_ = st.income_statement(a.id, dt.date(2026, 1, 1), end)
    assert (is_["total_revenue"], is_["total_expense"], is_["net"]) == (D("9000.00"), D("2000.00"), D("7000.00"))
    cf = st.cash_flow(a.id, dt.date(2026, 1, 1), end)
    assert cf["reconciles"] and cf["totals"]["financing"] == D("1000000.00") and cf["totals"]["operating"] == D("3000.00")
    eq = st.equity_changes(a.id, dt.date(2026, 1, 1), end)
    assert eq["totals"]["closing"] == bs["totals"]["equity"]
    entry, net = st.close_year(a, ctx["acc"], 2026)
    assert net == D("7000.00") and entry.entry_type == "closing"
    bs2 = st.balance_sheet(a.id, end)
    assert bs2["balanced"] and bs2["unclosed_result"] == 0 and bs2["totals"]["equity"] == bs["totals"]["equity"]
    assert st.income_statement(a.id, dt.date(2026, 1, 1), end)["net"] == D("7000.00")  # apuramento excluído
    assert acc.get_period(a, dt.date(2026, 6, 1)).is_closed
    with pytest.raises(AccountingError, match="já foi encerrado"):
        st.close_year(a, ctx["acc"], 2026)
    st.reopen_year(a, ctx["acc"], 2026, "Ajustamento de auditoria")
    assert st.balance_sheet(a.id, end)["unclosed_result"] == D("7000.00")
    assert st.income_statement(a.id, dt.date(2026, 1, 1), end)["net"] == D("7000.00")
    entry2, _ = st.close_year(a, ctx["acc"], 2026)
    assert st.year_closed(a.id, 2026)


# ---------------------------------------------------------------- irregularidades e saúde

def test_irregularity_detection(ctx, db):
    a = ctx["a"]
    for _ in range(2):
        e = _expense(ctx, "1000")  # mesmo documento FX-1 do mesmo fornecedor
        fin.submit_expense(e, ctx["acc"]); fin.approve_expense(e, ctx["dir"])
    fin.register_payment(a, ctx["acc"], "out", M3, "500", "cash", ctx["bank"].id, partner_id=ctx["supplier"].id)
    new, detected = run_detection(a, ctx["acc"])
    rules = {i.rule for i in Irregularity.query.filter_by(company_id=a.id)}
    assert {"R01", "R03", "R07"} <= rules
    assert run_detection(a, ctx["acc"])[0] == 0  # sem duplicados ao repetir
    assert all("Possível" in i.title or i.rule != "R01" for i in Irregularity.query.filter_by(rule="R01"))


def test_health_insufficient_data(setup):
    data = health.compute(setup["a"].id, dt.date(2026, 6, 30))
    assert data["score"] is None and health.band(None)[1] == "Dados insuficientes"


# ---------------------------------------------------------------- documentos

PDF = b"%PDF-1.4\n%\xe2\xe3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def test_document_upload_validation_isolation_and_versions(client, ctx, db, app):
    login(client, "contabilista@a.test")
    r = client.post("/documentos/carregar", data={"file": (io.BytesIO(b"MZ\x90 not a pdf"), "virus.pdf"),
                                                   "category": "Factura"}, content_type="multipart/form-data")
    assert Document.query.count() == 0  # assinatura não corresponde
    r = client.post("/documentos/carregar", data={"file": (io.BytesIO(b"x"), "script.exe")},
                    content_type="multipart/form-data")
    assert Document.query.count() == 0
    client.post("/documentos/carregar", data={"file": (io.BytesIO(PDF), "f.pdf"), "title": "Factura 1",
                                              "category": "Factura"}, content_type="multipart/form-data")
    doc = Document.query.one()
    assert client.get(f"/documentos/{doc.id}/ficheiro").data == PDF
    client.post("/documentos/carregar", data={"file": (io.BytesIO(PDF + b" "), "f2.pdf"), "replaces": str(doc.id)},
                content_type="multipart/form-data")
    assert Document.query.count() == 2 and Document.query.filter_by(is_latest=True).one().version == 2
    client.post("/logout")
    login(client, "contabilista@b.test")
    assert client.get(f"/documentos/{doc.id}/ficheiro").status_code == 404
    assert client.get(f"/documentos/{doc.id}").status_code == 404


# ---------------------------------------------------------------- auditoria

def test_finding_lifecycle_and_report_approval(ctx, db):
    a = ctx["a"]
    internal, external = ctx["aud"], ctx["ext"]
    audit = Audit(company_id=a.id, code="A1", title="T", audit_type="internal", lead_id=internal.id,
                  start_date=M3, end_date=M3 + dt.timedelta(days=10))
    db.session.add(audit)
    db.session.flush()
    f = AuditFinding(audit_id=audit.id, code="C01", title="X", condition="Y")
    db.session.add(f)
    db.session.flush()
    audit_work.transition_finding(f, internal, "analysis", None, a.id)
    audit_work.transition_finding(f, internal, "confirmed", None, a.id)
    with pytest.raises(AccountingError, match="autorização"):  # auditor não implementa acções da gestão
        audit_work.transition_finding(f, internal, "implementing", None, a.id)
    with pytest.raises(AccountingError, match="resposta da gestão"):
        audit_work.transition_finding(f, ctx["dir"], "implementing", None, a.id)
    f.management_response, f.corrective_action = "Ok", "Acção"
    audit_work.transition_finding(f, ctx["dir"], "implementing", None, a.id)
    audit_work.transition_finding(f, ctx["dir"], "implemented", None, a.id)
    audit_work.transition_finding(f, internal, "verifying", None, a.id)
    with pytest.raises(AccountingError, match="verificação"):
        audit_work.transition_finding(f, internal, "closed", "curto", a.id)
    with pytest.raises(AccountingError, match="autorização"):  # director não encerra constatações
        audit_work.transition_finding(f, ctx["dir"], "closed", "Medida verificada no local", a.id)
    audit_work.transition_finding(f, internal, "closed", "Medida verificada no local", a.id)
    assert f.status == "closed" and f.verified_by_id == internal.id
    # papel de trabalho: revisão por pessoa diferente
    wp = AuditWorkpaper(audit_id=audit.id, reference="A.1", title="t", content="c", prepared_by_id=internal.id)
    db.session.add(wp)
    db.session.flush()
    audit_work.save_workpaper(wp, internal, "t2", "c2", None, a.id)
    assert wp.version == 2 and len(wp.versions) == 1
    audit_work.submit_workpaper(wp, internal, a.id)
    with pytest.raises(AccountingError, match="supervisor"):
        audit_work.review_workpaper(wp, internal, True, None, a.id)
    audit_work.review_workpaper(wp, external, True, "ok", a.id)
    with pytest.raises(AccountingError, match="aprovados"):
        audit_work.save_workpaper(wp, internal, "x", "y", None, a.id)
    # relatório: aprovação só por auditor autorizado diferente do preparador e com parecer seleccionado
    rep = AuditReport(audit_id=audit.id, prepared_by_id=internal.id, status="review")
    db.session.add(rep)
    db.session.flush()
    with pytest.raises(AccountingError, match="parecer"):
        audit_work.approve_report(rep, external, a.id)
    rep.opinion_type = "qualified"
    rep.opinion_text = audit_work.opinion_template("qualified", audit, a)
    assert "Empresa A" in rep.opinion_text
    with pytest.raises(AccountingError, match="auditor autorizado"):
        audit_work.approve_report(rep, ctx["dir"], a.id)
    with pytest.raises(AccountingError, match="diferente"):
        audit_work.approve_report(rep, internal, a.id)
    audit_work.approve_report(rep, external, a.id)
    assert rep.status == "approved"


def test_auditors_cannot_operate_finance(client, ctx):
    login(client, "auditor@a.test")
    assert client.get("/financas/facturas").status_code == 200  # consulta permitida
    for url in ("/financas/facturas/nova", "/financas/despesas/nova", "/tesouraria/contas/novo", "/salarios/colaboradores/novo",
                "/activos/lista/novo", "/fiscal/impostos/novo"):
        assert client.get(url).status_code == 403, url
    assert client.post("/fiscal/iva/apurar", data={"year": 2026, "month": 3}).status_code == 403
    assert client.post("/orcamento/novo", data={"year": 2026, "name": "x"}).status_code == 403


def test_http_invoice_flow_and_pdf(client, ctx, db):
    login(client, "contabilista@a.test")
    r = client.post("/financas/facturas/nova", data={
        "doc_type": "FT", "client_id": ctx["client"].id, "date": "2026-03-10", "due_date": "2026-04-09",
        "item_description": ["Serviço"], "item_quantity": ["2"], "item_price": ["1 500,00"], "item_discount": ["0"],
        "item_tax": [str(ctx["iva"].id)], "item_account": [str(account(ctx["a"], "72").id)], "action": "issue"})
    assert r.status_code == 302
    inv = Invoice.query.one()
    assert inv.total == D("3480.00") and inv.status == "issued"
    pdf = client.get(f"/financas/facturas/{inv.id}/pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    xl = client.get("/financas/facturas?export=xlsx")
    assert xl.data[:2] == b"PK"
    # outra empresa não vê a factura
    client.post("/logout")
    login(client, "contabilista@b.test")
    assert client.get(f"/financas/facturas/{inv.id}").status_code == 404
    assert client.get(f"/financas/facturas/{inv.id}/pdf").status_code == 404
