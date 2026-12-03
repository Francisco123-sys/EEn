"""Dados DEMONSTRATIVOS. Tudo é fictício e a empresa fica marcada com is_demo=True.

Os dados são criados através dos próprios serviços do sistema (facturação, despesas, salários, depreciações,
IVA, tesouraria, auditoria), por isso os saldos e relatórios resultam de operações reais no sistema.
"""
import calendar
import datetime as dt
import random
import secrets
import uuid
from decimal import Decimal

from app.extensions import db
from app.models import (Account, Asset, Audit, AuditEvidence, AuditFinding, AuditProgram, AuditReport, AuditTask,
                        AuditWorkpaper, BankAccount, Budget, BudgetItem, Client, Company, CostCenter, Department,
                        Document, Employee, InternalControl, Notification, Product, Risk, Role, Supplier, Tax, TaxObligation,
                        User, utcnow)
from app.services import accounting as acc
from app.services import assets as asset_svc
from app.services import commitments as com
from app.services import finance as fin
from app.services import stock as stock_svc
from app.services import payroll as pay_svc
from app.services import tax as tax_svc
from app.services import treasury as tre
from app.services.chart_of_accounts import install_chart
from app.services.permissions import sync_roles
from app.services.settings import set_setting
from app.utils.dates import today

DEMO_NUIT = "999999001"
D = Decimal

DEMO_USERS = [
    ("contabilista@demo.financepro.local", "Ana Contabilista (Demo)", "contabilista"),
    ("director@demo.financepro.local", "Carlos Director (Demo)", "director"),
    ("gestora@demo.financepro.local", "Marta Gestora Financeira (Demo)", "director"),
    ("auditor.interno@demo.financepro.local", "Rita Auditora Interna (Demo)", "auditor_interno"),
    ("auditor.externo@demo.financepro.local", "João Auditor Externo (Demo)", "auditor_externo"),
]


def _pdf_bytes(title):
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, "DOCUMENTO FICTICIO DE DEMONSTRACAO")
    pdf.ln(12)
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 8, title.encode("latin-1", "replace").decode("latin-1"))
    return bytes(pdf.output())


def _attach(company, user, entity_type, entity_id, title, category="Factura"):
    from app.services.documents import storage
    import hashlib
    data = _pdf_bytes(title)
    key = f"{company.id}/{uuid.uuid4().hex}/demo.pdf"
    storage().put(key, data, "application/pdf")
    db.session.add(Document(company_id=company.id, title=title, category=category, filename="demo.pdf",
                            storage_key=key, mime_type="application/pdf", size=len(data),
                            sha256=hashlib.sha256(data + key.encode()).hexdigest(), entity_type=entity_type,
                            entity_id=entity_id, uploaded_by_id=user.id))


def _month_end(y, m):
    return dt.date(y, m, calendar.monthrange(y, m)[1])


def seed_demo():
    """Cria a empresa demonstrativa. Devolve a palavra-passe dos utilizadores demo, ou None se já existir."""
    sync_roles()
    if Company.query.filter_by(nuit=DEMO_NUIT).first():
        return None
    rng = random.Random(2026)
    t = today()
    year = t.year
    company = Company(name="Sol Nascente Comércio, Lda [DEMONSTRAÇÃO]", nuit=DEMO_NUIT, is_demo=True,
                      activity="Comércio a retalho de equipamento (fictício)", address="Av. Exemplo, 100, Maputo (fictício)",
                      phone="+258 00 000 0000", email="geral@demo.financepro.local",
                      legal_representative="Representante Fictício", share_capital=D("5000000.00"),
                      currency="MZN", fiscal_year_start_month=1, tax_regime="Regime geral (a confirmar)")
    db.session.add(company)
    db.session.flush()
    accounts = install_chart(company.id)
    mobile = Account(company_id=company.id, code="12.3", name="Carteiras móveis (M-Pesa / e-Mola)", type="asset",
                     category="bank", parent=accounts["12"])
    db.session.add(mobile)
    db.session.flush()
    set_setting(company.id, "expense_two_level_threshold", "250000.00")

    # ---------------------------------------------------------------- estrutura e utilizadores
    adm = Department(company_id=company.id, code="ADM", name="Administração e Finanças")
    com = Department(company_id=company.id, code="COM", name="Comercial")
    log = Department(company_id=company.id, code="LOG", name="Logística")
    db.session.add_all([adm, com, log])
    db.session.flush()
    cc = {k: CostCenter(company_id=company.id, department_id=d.id, code=f"CC-{k}", name=n)
          for k, d, n in (("ADM", adm, "Administração"), ("COM", com, "Loja e vendas"), ("LOG", log, "Armazém e transporte"))}
    db.session.add_all(cc.values())

    password = "Demo-" + secrets.token_urlsafe(9)
    users = {}
    for email, name, role in DEMO_USERS:
        u = User(email=email, name=name, company_id=company.id)
        u.set_password(password)
        u.roles = [Role.query.filter_by(code=role).one()]
        db.session.add(u)
        users[email.split("@")[0]] = u
    db.session.flush()
    accountant, director, manager = users["contabilista"], users["director"], users["gestora"]
    internal, external = users["auditor.interno"], users["auditor.externo"]

    tax_svc.install_reference_taxes(company, dt.date(2020, 1, 1))
    iva = Tax.query.filter_by(company_id=company.id, code="IVA").one()

    bank = BankAccount(company_id=company.id, name="BCI — Conta à ordem (fictícia)", kind="bank", bank_name="Banco fictício",
                       number="0000 0000 0000 0000 000 00", account_id=accounts["12.1"].id)
    cash = BankAccount(company_id=company.id, name="Caixa da loja", kind="cash", account_id=accounts["11"].id)
    mpesa = BankAccount(company_id=company.id, name="M-Pesa empresarial (registo manual)", kind="mobile",
                        account_id=mobile.id)
    db.session.add_all([bank, cash, mpesa])

    clients = []
    for i, (name, nuit, limit) in enumerate([("Escola Primária Horizonte (fictícia)", "999000101", 1500000),
                                              ("Clínica Bem-Estar, Lda (fictícia)", "999000102", 800000),
                                              ("Hotel Costa Azul (fictício)", "999000103", 0),
                                              ("Construtora Muralha, SA (fictícia)", "999000104", 600000),
                                              ("ONG Mãos Unidas (fictícia)", "999000105", 0)], start=1):
        c = Client(company_id=company.id, code=f"C{i:04d}", name=name, nuit=nuit, credit_limit=D(limit),
                   payment_terms_days=30, email=f"cliente{i}@demo.financepro.local", phone="+258 00 000 000" + str(i))
        db.session.add(c)
        clients.append(c)
    suppliers = []
    for i, (name, nuit) in enumerate([("Distribuidora Índico, Lda (fictícia)", "999000201"),
                                      ("Imobiliária Central (fictícia)", "999000202"),
                                      ("Energia & Água — conta fictícia", "999000203"),
                                      ("Combustíveis do Sul (fictícia)", "999000204"),
                                      ("TecnoSoluções, Lda (fictícia)", "999000205")], start=1):
        s = Supplier(company_id=company.id, code=f"F{i:04d}", name=name, nuit=nuit, payment_terms_days=30)
        db.session.add(s)
        suppliers.append(s)
    db.session.flush()
    dist, landlord, utility, fuel, tech = suppliers

    employees = []
    for i, (name, pos, dept, ccode, base, allow) in enumerate([
            ("Paulo Matsinhe (fictício)", "Gerente de loja", com, "COM", 85000, 7500),
            ("Luísa Chissano (fictícia)", "Técnica de contabilidade", adm, "ADM", 62000, 5000),
            ("Arlindo Mabunda (fictício)", "Vendedor", com, "COM", 28000, 2500),
            ("Telma Cossa (fictícia)", "Vendedora", com, "COM", 28000, 2500),
            ("Hélder Nhantumbo (fictício)", "Fiel de armazém", log, "LOG", 24000, 2000),
            ("Sónia Macamo (fictícia)", "Motorista", log, "LOG", 22000, 2000)], start=1):
        e = Employee(company_id=company.id, code=f"E{i:03d}", name=name, position=pos, department_id=dept.id,
                     cost_center_id=cc[ccode].id, hire_date=dt.date(year - 1, 6, 1), base_salary=D(base),
                     allowances=D(allow), nuit=f"99900030{i}", inss_number=f"INSS-DEMO-{i:04d}")
        db.session.add(e)
        employees.append(e)
    db.session.flush()

    # ---------------------------------------------------------------- abertura
    opening = acc.create_entry(company, accountant, dt.date(year, 1, 2), "Realização do capital social",
                               [acc.L(accounts["12.1"], debit=D("5000000")), acc.L(accounts["51"], credit=D("5000000"))],
                               document_ref="ACTA-01", entry_type="opening")
    acc.submit_entry(opening, accountant)
    acc.approve_entry(opening, director)
    acc.post_entry(opening, accountant)
    tre.transfer(company, accountant, bank, cash, D("150000"), dt.date(year, 1, 3), "Fundo de caixa inicial")
    tre.transfer(company, accountant, bank, mpesa, D("50000"), dt.date(year, 1, 3), "Carregamento da carteira M-Pesa")

    def expense(date, supplier, desc, account, net, vat=True, ccode="ADM", doc=None, pay_on=None, pay_from=None,
                attach=True, status="paid"):
        e = fin.save_expense(company, accountant, None, {
            "supplier_id": supplier.id if supplier else None, "supplier_doc": doc, "date": date,
            "due_date": date + dt.timedelta(days=30), "description": desc, "expense_account_id": account.id,
            "cost_center_id": cc[ccode].id, "net": D(net), "tax_amount": (D(net) * D("0.16")).quantize(D("0.01")) if vat else D(0)})
        if attach:
            _attach(company, accountant, "expense", e.id, f"Factura {doc or e.number} — {desc}")
        if status == "draft":
            return e
        fin.submit_expense(e, accountant)
        if status == "pending":
            return e
        fin.approve_expense(e, director)
        if e.status == "pending":
            fin.approve_expense(e, manager)
        if status == "paid" and pay_on and pay_on <= t:
            fin.register_payment(company, accountant, "out", pay_on, e.total, "transfer" if pay_from is bank else "cash",
                                 (pay_from or bank).id, expense_id=e.id, reference=f"TRF-{e.number[-4:]}")
        return e

    # Aquisição de activos (despesa na conta 32) + registo patrimonial
    for code, name, cat, value, life, method, ccode in (
            ("AF-001", "Viatura de distribuição (fictícia)", "Veículos", 1450000, 60, "straight_line", "LOG"),
            ("AF-002", "Computadores e servidor (fictícios)", "Computadores", 380000, 36, "straight_line", "ADM"),
            ("AF-003", "Mobiliário da loja (fictício)", "Mobiliário", 260000, 96, "declining", "COM")):
        acq = dt.date(year, 1, 10)
        expense(acq, tech if cat != "Veículos" else dist, f"Aquisição: {name}", accounts["32"], value, ccode=ccode,
                doc=f"FA-{code}", pay_on=acq + dt.timedelta(days=5), pay_from=bank)
        db.session.add(Asset(company_id=company.id, code=code, name=name, category=cat, acquisition_date=acq,
                             acquisition_value=D(value), useful_life_months=life, method=method,
                             residual_value=D(value) * D("0.05"), location="Sede (fictícia)", responsible="Paulo Matsinhe",
                             cost_center_id=cc[ccode].id, status="active"))
    db.session.flush()

    # Orçamento anual (preparado pela contabilista, aprovado pelo director)
    budget = Budget(company_id=company.id, year=year, name="Orçamento anual", created_by_id=accountant.id,
                    notes="Orçamento fictício de demonstração.")
    db.session.add(budget)
    db.session.flush()
    for code, amount, ccode in (("61", 7800000, None), ("62.1", 240000, None), ("62.2", 720000, None),
                                ("62.4", 260000, None), ("62.9", 60000, None), ("63.1", 4300000, None),
                                ("63.2", 180000, None), ("64", 420000, None), ("71", 13500000, None), ("72", 1400000, None)):
        db.session.add(BudgetItem(budget_id=budget.id, account_id=accounts[code].id, amount=D(amount),
                                  cost_center_id=cc[ccode].id if ccode else None))
    budget.status, budget.approved_by_id, budget.approved_at = "approved", director.id, utcnow()

    # ---------------------------------------------------------------- operação mensal
    last_month = t.month if t.day >= 6 else max(1, t.month - 1)
    overdue_target = None
    for m in range(1, last_month + 1):
        me = _month_end(year, m)
        # vendas
        for day, client in ((5, clients[(m - 1) % 5]), (16, clients[(m + 1) % 5]), (24, clients[(m + 3) % 5])):
            date = dt.date(year, m, min(day, calendar.monthrange(year, m)[1]))
            if date > t:
                continue
            qty = rng.randint(8, 16)
            items = [{"description": "Equipamento informático (fictício)", "quantity": D(qty),
                      "unit_price": D(rng.randint(26, 38) * 1000), "discount_pct": D(rng.choice([0, 0, 5])),
                      "tax_id": iva.id, "revenue_account_id": accounts["71"].id},
                     {"description": "Instalação e assistência técnica", "quantity": D(1),
                      "unit_price": D(rng.randint(15, 60) * 1000), "discount_pct": D(0), "tax_id": iva.id,
                      "revenue_account_id": accounts["72"].id}]
            inv = fin.save_invoice(company, accountant, None, client.id, "FT", date, date + dt.timedelta(days=30), items)
            fin.issue_invoice(inv, accountant)
            if inv.due_date <= t:
                if m == last_month - 2 and day == 16 and overdue_target is None:
                    overdue_target = inv  # fica vencida e por pagar
                    continue
                if (m + day) % 7 == 0:
                    fin.register_payment(company, accountant, "in", inv.due_date - dt.timedelta(days=3),
                                         (inv.total / 2).quantize(D("0.01")), "transfer", bank.id, invoice_id=inv.id,
                                         reference=f"REC-{inv.number[-4:]}A")
                else:
                    method, acct = ("mpesa", mpesa) if day == 24 else ("transfer", bank)
                    fin.register_payment(company, accountant, "in", min(inv.due_date - dt.timedelta(days=rng.randint(0, 8)), t),
                                         inv.balance, method, acct.id, invoice_id=inv.id,
                                         reference=f"REC-{inv.number[-4:]}")
        # vendas a dinheiro no balcão (receitas sem factura)
        d_cash = dt.date(year, m, 12)
        if d_cash <= t:
            fin.register_revenue(company, accountant, {
                "date": d_cash, "client_id": None, "description": f"Vendas a dinheiro ao balcão {m:02d}/{year}",
                "revenue_account_id": accounts["71"].id, "bank_account_id": cash.id, "cost_center_id": cc["COM"].id,
                "method": "cash", "net": D(rng.randint(60, 110) * 1000), "tax_amount": None, "reference": f"VD-{m:02d}"})
            fin.register_revenue(company, accountant, {
                "date": d_cash, "client_id": None, "description": "Reparações pagas por M-Pesa",
                "revenue_account_id": accounts["72"].id, "bank_account_id": mpesa.id, "cost_center_id": cc["COM"].id,
                "method": "mpesa", "net": D(rng.randint(15, 40) * 1000), "tax_amount": None, "reference": f"MP-{m:02d}"})
            tre.transfer(company, accountant, cash, bank, D(60000), dt.date(year, m, 13), "Depósito da receita da loja")
        # compras e despesas
        d1 = dt.date(year, m, 3)
        if d1 <= t:
            expense(d1, dist, f"Compra de mercadorias {m:02d}/{year}", accounts["61"], rng.randint(420, 560) * 1000,
                    ccode="LOG", doc=f"FD-{year}{m:02d}1", pay_on=d1 + dt.timedelta(days=28), pay_from=bank)
            expense(dt.date(year, m, 5), landlord, f"Renda da loja {m:02d}/{year}", accounts["62.2"], 60000, vat=False,
                    ccode="COM", doc=f"REC-R{m:02d}", pay_on=dt.date(year, m, 6), pay_from=bank)
            expense(dt.date(year, m, 8), utility, f"Energia e água {m:02d}/{year}", accounts["62.1"],
                    rng.randint(14, 22) * 1000, ccode="ADM", doc=f"EDM-{m:02d}", pay_on=dt.date(year, m, 9),
                    pay_from=cash, attach=(m != 4))
            if m % 2 == 0:
                expense(dt.date(year, m, 11), fuel, f"Combustíveis {m:02d}/{year}", accounts["62.4"],
                        rng.randint(30, 48) * 1000, ccode="LOG", doc=f"CB-{m:02d}", pay_on=dt.date(year, m, 14),
                        pay_from=bank)
        # salários (mês fechado)
        if me < t or (m == t.month and t.day >= 25):
            pr = pay_svc.create_payroll(company, accountant, year, m)
            if m == 3:
                pr.items[2].overtime_hours = D(12)
                pr.items[4].absence_days = D(2)
                pay_svc.calculate(pr)
            pay_svc.approve_payroll(pr, director)
            pay_svc.post_payroll(pr, accountant)
            if me + dt.timedelta(days=2) <= t:
                pay_svc.pay_salaries(pr, accountant, bank, min(me + dt.timedelta(days=1), t))
        # depreciações
        if me < t:
            asset_svc.run_depreciation(company, accountant, year, m)
        # IVA e obrigações
        if me < t:
            _, ob, _ = tax_svc.settle_vat(company, accountant, year, m)
    db.session.flush()
    # pagar obrigações vencidas (uma fica em atraso de propósito)
    late_done = False
    for ob in TaxObligation.query.filter_by(company_id=company.id, status="pending").order_by(TaxObligation.due_date):
        if ob.due_date <= t:
            if not late_done and ob.tax.kind == "IRPS" and ob.due_date < t - dt.timedelta(days=20):
                tax_svc.pay_obligation(ob, accountant, bank, ob.due_date + dt.timedelta(days=9), "PAG-ATRASO")
                late_done = True
                continue
            if ob.period_month == last_month - 1 and ob.tax.kind == "IVA":
                continue  # IVA do mês anterior ainda por pagar
            tax_svc.pay_obligation(ob, accountant, bank, ob.due_date - dt.timedelta(days=2), f"DUC-{ob.id:04d}")

    # ---------------------------------------------------------------- trabalho em curso e indícios
    cur = dt.date(year, t.month, min(t.day, 20))
    expense(cur, tech, "Licenças de software (aguarda aprovação)", accounts["62.9"], 45000, doc="TS-LIC-01",
            status="pending")
    expense(cur, dist, "Compra urgente de mercadorias (duplicada?)", accounts["61"], 120000, doc=f"FD-{year}{t.month:02d}1",
            ccode="LOG", status="draft")  # mesmo n.º de documento de uma compra anterior → indício R01
    fin.register_payment(company, accountant, "out", cur, D("35000"), "transfer", bank.id, partner_id=tech.id,
                         reference="ADIANT-01", notes="Adiantamento sem despesa aprovada (exemplo)")
    draft_inv = fin.save_invoice(company, accountant, None, clients[0].id, "FT", cur, cur + dt.timedelta(days=30),
                                 [{"description": "Proposta em preparação", "quantity": D(2), "unit_price": D(45000),
                                   "discount_pct": D(0), "tax_id": iva.id, "revenue_account_id": None}])
    proforma = fin.save_invoice(company, accountant, None, clients[2].id, "FP", cur, cur + dt.timedelta(days=15),
                                [{"description": "Equipamento para quartos (orçamento)", "quantity": D(20),
                                  "unit_price": D(15000), "discount_pct": D(5), "tax_id": iva.id, "revenue_account_id": None}])
    fin.issue_invoice(proforma, accountant)
    pending_entry = acc.create_entry(company, accountant, cur, "Regularização de inventário (aguarda aprovação)",
                                     [acc.L(accounts["61"], debit=D("18500")), acc.L(accounts["26"], credit=D("18500"))],
                                     document_ref="INV-CONT-01")
    acc.submit_entry(pending_entry, accountant)

    # Extracto bancário: importar movimentos reais dos últimos ~45 dias + uma comissão não lançada
    lines = tre.unmatched_lines(bank)
    recent = [l for l in lines if l.entry.date >= t - dt.timedelta(days=45)]
    rows = ["data;descricao;valor;referencia"]
    for l in recent:
        rows.append(f"{l.entry.date.isoformat()};{l.entry.description[:60].replace(';', ',')};"
                    f"{tre.line_amount(l)};{(l.entry.document_ref or '').replace(';', ',')}")
    rows.append(f"{(t - dt.timedelta(days=35)).isoformat()};Comissão de manutenção de conta;-850.00;COM-BANCO")
    tre.import_statement(bank, "\n".join(rows))
    tre.auto_match(bank, accountant)
    tre.close_cash(cash, accountant, t - dt.timedelta(days=1), tre.book_balance(cash, t - dt.timedelta(days=1)) - D("200"),
                   "Diferença de 200 MT por explicar (exemplo)")

    # Encerrar meses anteriores ao trimestre corrente
    for m in range(1, max(1, t.month - 2)):
        acc.close_period(acc.get_period(company, dt.date(year, m, 1)), accountant)

    # ---------------------------------------------------------------- riscos e controlos
    risk_rows = [
        ("R-001", "Concentração de vendas a crédito sem análise de risco", "Financeiro", 4, 4, 3, 3,
         "Limites de crédito no sistema", "Rever limites trimestralmente"),
        ("R-002", "Pagamentos sem dupla autorização", "Operacional", 3, 5, 2, 4,
         "Aprovação em dois níveis acima de 250 000 MT", "Alargar a dupla autorização aos adiantamentos"),
        ("R-003", "Atraso na entrega de declarações fiscais", "Fiscal", 4, 5, 2, 4,
         "Calendário fiscal com alertas", "Responsável fiscal designado"),
        ("R-004", "Perda de dados por falta de cópias de segurança", "Sistemas de informação", 2, 5, 1, 5,
         "Backups automáticos da base de dados", "Teste de reposição semestral"),
        ("R-005", "Diferenças de inventário não explicadas", "Operacional", 4, 3, 3, 3,
         "Contagem anual", "Contagens cíclicas trimestrais"),
        ("R-006", "Acesso partilhado a contas de utilizador", "Conformidade", 3, 3, 1, 3,
         "Política de palavras-passe e 2FA", "2FA obrigatória para perfis com aprovação"),
    ]
    risks = {}
    for code, title, cat, p, i, rp, ri, ctrl, plan in risk_rows:
        r = Risk(company_id=company.id, code=code, title=title, category=cat, probability=p, impact=i,
                 residual_probability=rp, residual_impact=ri, existing_controls=ctrl, mitigation_plan=plan,
                 owner="Responsável fictício", status="mitigating", description="Risco fictício para demonstração.",
                 due_date=dt.date(year, 12, 31))
        db.session.add(r)
        risks[code] = r
    db.session.flush()
    for code, name, risk, ctype, eff in (("CI-01", "Aprovação de despesas em dois níveis", "R-002", "preventive", "effective"),
                                         ("CI-02", "Reconciliação bancária mensal", "R-002", "detective", "partial"),
                                         ("CI-03", "Calendário fiscal com alertas", "R-003", "preventive", "effective"),
                                         ("CI-04", "Contagem física de inventário", "R-005", "detective", "ineffective")):
        db.session.add(InternalControl(company_id=company.id, code=code, name=name, risk_id=risks[risk].id,
                                       control_type=ctype, frequency="Mensal", owner="Responsável fictício",
                                       last_test_date=t - dt.timedelta(days=40), effectiveness=eff))

    # ---------------------------------------------------------------- auditoria
    audit = Audit(company_id=company.id, code=f"AUD-{year}-001", title="Auditoria ao ciclo de compras e pagamentos",
                  audit_type="internal", objectives="Avaliar a eficácia dos controlos sobre compras, aprovação e pagamento.",
                  scope=f"Despesas e pagamentos de 01/01/{year} a {t:%d/%m/%Y}.",
                  criteria="Procedimentos internos de aprovação; segregação de funções; documentação de suporte.",
                  department_id=adm.id, lead_id=internal.id, team="Rita (fictícia), João (fictício)",
                  start_date=t - dt.timedelta(days=30), end_date=t + dt.timedelta(days=20),
                  methodology="Análise documental, testes de controlo por amostragem e entrevistas.",
                  resources="2 auditores, 15 dias", status="in_progress")
    db.session.add(audit)
    db.session.flush()
    prog = AuditProgram(audit_id=audit.id, title="Aprovação e pagamento de despesas",
                        objective="Verificar que todas as despesas pagas foram aprovadas e documentadas.")
    db.session.add(prog)
    db.session.flush()
    for proc, ttype, status, result in (
            ("Seleccionar 25 despesas e verificar aprovação prévia", "control", "done",
             "24/25 com aprovação conforme; 1 pagamento sem despesa aprovada."),
            ("Confirmar existência de comprovativo em cada despesa da amostra", "substantive", "done",
             "1 despesa de energia sem factura anexada."),
            ("Reconciliar pagamentos com o extracto bancário", "substantive", "in_progress", None),
            ("Revisão analítica da evolução mensal das compras", "analytical", "pending", None)):
        db.session.add(AuditTask(program_id=prog.id, procedure=proc, task_type=ttype, status=status, result=result,
                                 sample="25 despesas (amostra aleatória)", responsible_id=internal.id,
                                 due_date=t + dt.timedelta(days=10), evidence_required="Factura, aprovação, comprovativo"))
    wp1 = AuditWorkpaper(audit_id=audit.id, reference="A.1", title="Teste de aprovação de despesas",
                         content="Amostra de 25 despesas. Verificada a existência de aprovação no sistema antes do "
                                 "pagamento. Excepção: adiantamento ADIANT-01 pago sem despesa aprovada.",
                         cross_refs="C01", prepared_by_id=internal.id, status="approved", reviewed_by_id=external.id,
                         reviewed_at=utcnow(), review_notes="Conforme; documentar a excepção na constatação C01.")
    wp2 = AuditWorkpaper(audit_id=audit.id, reference="A.2", title="Teste de documentação de suporte",
                         content="Verificada a existência de documentos anexos nas despesas da amostra.",
                         cross_refs="C02", prepared_by_id=internal.id, status="in_review")
    db.session.add_all([wp1, wp2])
    f1 = AuditFinding(audit_id=audit.id, code="C01", title="Pagamento efectuado sem despesa aprovada",
                      criteria="Todos os pagamentos a fornecedores exigem despesa aprovada.",
                      condition="O adiantamento ADIANT-01 (35 000 MT) foi pago sem despesa associada.",
                      cause="O sistema permite adiantamentos sem circuito de aprovação.",
                      consequence="Risco de pagamentos indevidos.", risk_level="high",
                      recommendation="Sujeitar adiantamentos a aprovação prévia do director.",
                      management_response="Concordamos. Será criado o procedimento de aprovação de adiantamentos.",
                      corrective_action="Procedimento escrito e configuração de alertas.", responsible="Director (fictício)",
                      due_date=t + dt.timedelta(days=30), status="implementing")
    f2 = AuditFinding(audit_id=audit.id, code="C02", title="Despesa sem comprovativo anexado",
                      criteria="Cada despesa aprovada deve ter o documento de suporte.",
                      condition="Despesa de energia de Abril sem factura anexada.", cause="Esquecimento no registo.",
                      consequence="Dificuldade de prova perante a Autoridade Tributária.", risk_level="moderate",
                      recommendation="Anexar a factura e reforçar a verificação mensal.",
                      management_response="Factura obtida junto do fornecedor.", corrective_action="Anexada.",
                      responsible="Contabilista (fictícia)", due_date=t - dt.timedelta(days=5), status="closed",
                      verified_by_id=external.id, verified_at=utcnow(),
                      verification_notes="Verificada a anexação da factura no sistema.")
    f3 = AuditFinding(audit_id=audit.id, code="C03", title="Contagens de inventário pouco frequentes",
                      criteria="Boas práticas de controlo de inventário.", condition="Apenas uma contagem anual.",
                      risk_level="moderate", recommendation="Contagens cíclicas trimestrais.",
                      responsible="Logística (fictício)", due_date=t - dt.timedelta(days=3), status="confirmed")
    db.session.add_all([f1, f2, f3])
    db.session.flush()
    db.session.add(AuditEvidence(audit_id=audit.id, finding_id=f1.id, description="Extracto do pagamento ADIANT-01",
                                 status="requested", requested_by_id=internal.id))
    db.session.add(AuditReport(audit_id=audit.id, prepared_by_id=internal.id, status="draft",
                               executive_summary="Minuta fictícia: os controlos de compras funcionam na generalidade, "
                                                 "com excepções identificadas nos adiantamentos e na documentação.",
                               limitations="Amostra limitada a 25 despesas."))
    db.session.add(Audit(company_id=company.id, code=f"AUD-{year}-002", title="Auditoria fiscal anual (planeada)",
                         audit_type="tax", lead_id=external.id, start_date=t + dt.timedelta(days=5),
                         end_date=t + dt.timedelta(days=40), status="planned",
                         objectives="Verificar o cumprimento das obrigações fiscais do exercício."))

    _seed_stock(company, accountant, director, bank, clients[0])

    # As notificações do histórico simulado não interessam; geram-se as actuais.
    db.session.flush()
    Notification.query.filter_by(company_id=company.id).delete()
    from app.services.alerts import run_all_checks
    run_all_checks(company, accountant)
    db.session.commit()
    return password


def _seed_stock(company, accountant, director, bank, client):
    """Produtos, compra aprovada e venda a dinheiro (fictícios), através dos serviços de stock."""
    t = today()
    supplier = Supplier.query.filter_by(company_id=company.id).order_by(Supplier.id).first()
    catalogue = [("ARZ-25", "Arroz 25 kg (fictício)", "Alimentação", "saco", "1150", "1450", 10, 40),
                 ("OLE-05", "Óleo alimentar 5 L (fictício)", "Alimentação", "un", "480", "620", 15, 60),
                 ("ACU-01", "Açúcar 1 kg (fictício)", "Alimentação", "un", "68", "85", 50, 200),
                 ("SAB-12", "Sabão, caixa de 12 (fictício)", "Higiene", "cx", "310", "420", 8, 6)]
    products, lines = [], []
    for sku, name, category, unit, cost, price, minimum, qty in catalogue:
        p = Product(company_id=company.id, sku=sku, name=name, category=category, unit=unit, supplier_id=supplier.id,
                    purchase_price=D(cost), sale_price=D(price), min_stock=D(minimum))
        db.session.add(p)
        db.session.flush()
        products.append(p)
        lines.append((p, D(qty), D(cost), (D(cost) * qty).quantize(D("0.01"))))
    purchase = stock_svc.save_purchase(company, accountant, None, {
        "supplier_id": supplier.id, "supplier_doc": "FA-STK-001", "date": t, "due_date": t + dt.timedelta(days=30),
        "description": "Compra inicial de mercadorias", "tax_amount": 0, "cost_center_id": None}, lines)
    _attach(company, accountant, "expense", purchase.id, "Factura FA-STK-001 (fictícia)")
    fin.submit_expense(purchase, accountant)
    fin.approve_expense(purchase, director)
    if purchase.status == "pending":
        manager = User.query.filter_by(email="gestora@demo.financepro.local").one()
        fin.approve_expense(purchase, manager)
    items = [{"description": p.name, "quantity": D(q), "unit_price": p.sale_price, "discount_pct": D("0"),
              "tax_id": None, "revenue_account_id": None, "product_id": p.id}
             for p, q in ((products[0], 5), (products[1], 8))]
    sale = fin.save_invoice(company, accountant, None, client.id, "FT", t, t + dt.timedelta(days=30), items)
    fin.issue_invoice(sale, accountant)
    fin.register_payment(company, accountant, "in", t, sale.total, "transfer", bank.id, invoice_id=sale.id)
    # compromissos: despesa recorrente, empréstimo e adiantamento (fictícios)
    com.create_recurring(company, accountant, {
        "description": "Internet da loja (fictícia)", "supplier_id": supplier.id, "net": "3500",
        "expense_account_id": Account.query.filter_by(company_id=company.id, code="62.3").one().id,
        "start": t.replace(day=1) + dt.timedelta(days=32), "due_days": 10})
    com.create_loan(company, accountant, {"lender": "Banco fictício", "reference": "CT-DEMO-01", "date": t,
                                          "principal": "250000", "annual_rate": "18", "months": 24,
                                          "bank_account_id": bank.id})
    employee = Employee.query.filter_by(company_id=company.id, is_active=True).order_by(Employee.id).first()
    com.grant_advance(company, accountant, employee.id, t, "3000", "1000", bank.id, "Adiantamento de demonstração")
