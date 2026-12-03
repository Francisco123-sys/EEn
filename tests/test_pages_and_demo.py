"""Testes de fumo: todas as páginas carregam para cada perfil, e os dados demo são consistentes."""
import datetime as dt

import pytest

from app.models import Company, JournalEntry, User
from app.services import accounting as svc
from app.services.seed import seed_demo
from tests.conftest import login


@pytest.fixture()
def demo(app):
    password = seed_demo()
    return password, Company.query.filter_by(is_demo=True).one()


def test_demo_data_is_balanced_and_marked(demo):
    _, company = demo
    assert company.is_demo and "DEMONSTRAÇÃO" in company.name
    rows, totals = svc.trial_balance(company.id, dt.date(2000, 1, 1), dt.date(2100, 1, 1))
    assert totals.debit == totals.credit > 0
    s = svc.financial_summary(company.id, dt.date(2000, 1, 1), dt.date(2100, 1, 1))
    assert s["balance_check"] == 0
    for e in JournalEntry.query.filter_by(company_id=company.id):
        assert e.is_balanced
    assert seed_demo() is None  # idempotente


PAGES = ["/dashboard", "/contabilidade/lancamentos", "/contabilidade/lancamentos?status=posted&q=Vendas",
         "/contabilidade/contas", "/contabilidade/diario", "/contabilidade/razao", "/contabilidade/balancete",
         "/contabilidade/balancete?all=1", "/contabilidade/periodos", "/riscos/", "/riscos/?basis=residual",
         "/perfil", "/api/dashboard", "/api/pesquisa?q=12", "/api/notificacoes",
         "/contabilidade/lancamentos?export=csv", "/contabilidade/balancete?export=csv",
         "/contabilidade/contas?export=csv", "/contabilidade/diario?export=csv", "/riscos/?export=csv",
         # fase 3
         "/financas/facturas", "/financas/facturas?status=overdue", "/financas/facturas?export=pdf",
         "/financas/facturas?export=xlsx", "/financas/despesas", "/financas/despesas?sem_documento=1",
         "/financas/despesas?export=xlsx", "/financas/receitas", "/financas/pagamentos", "/financas/pagamentos?export=pdf",
         "/financas/clientes", "/financas/clientes?export=xlsx", "/financas/fornecedores", "/financas/antiguidade",
         "/financas/antiguidade?tipo=fornecedores&export=pdf", "/documentos/", "/notificacoes",
         # fase 4
         "/tesouraria/", "/tesouraria/contas", "/fiscal/", "/fiscal/obrigacoes", "/fiscal/obrigacoes?export=xlsx",
         "/salarios/folhas", "/salarios/colaboradores", "/activos/", "/activos/lista", "/activos/lista?export=pdf",
         "/orcamento/",
         # fase 5
         "/auditoria/", "/auditoria/irregularidades", "/auditoria/irregularidades?export=xlsx", "/auditoria/controlos",
         "/relatorios/", "/relatorios/balanco", "/relatorios/balanco?export=pdf", "/relatorios/balanco?export=xlsx",
         "/relatorios/resultados", "/relatorios/resultados?export=pdf", "/relatorios/fluxos-caixa",
         "/relatorios/fluxos-caixa?export=xlsx", "/relatorios/capital-proprio", "/relatorios/receitas-despesas",
         "/relatorios/receitas-despesas?tipo=despesas&export=csv", "/relatorios/saude",
         "/api/pesquisa?q=Hotel", "/api/pesquisa?q=999000"]

PERMS = [("/financas/", "finance.view"), ("/documentos/", "documents.view"), ("/tesouraria/", "treasury.view"),
         ("/fiscal/", "tax.view"), ("/salarios/", "payroll.view"), ("/activos/", "assets.view"),
         ("/orcamento/", "budget.view"), ("/auditoria/irregularidades", "irregularities.view"),
         ("/auditoria/controlos", "risks.view"), ("/auditoria/", "audit.view"), ("/relatorios/", "reports.view")]

DETAIL_MODELS = [("Invoice", "/financas/facturas/{}"), ("Invoice", "/financas/facturas/{}/pdf"),
                 ("Expense", "/financas/despesas/{}"), ("Payment", "/financas/pagamentos/{}"),
                 ("Payment", "/financas/pagamentos/{}/pdf"), ("Client", "/financas/clientes/{}"),
                 ("Supplier", "/financas/fornecedores/{}"), ("BankAccount", "/tesouraria/contas/{}"),
                 ("BankAccount", "/tesouraria/contas/{}/reconciliacao"), ("Payroll", "/salarios/folhas/{}"),
                 ("Payroll", "/salarios/folhas/{}?export=pdf"), ("Employee", "/salarios/colaboradores/{}"),
                 ("Asset", "/activos/{}"), ("Budget", "/orcamento/{}"), ("Audit", "/auditoria/{}"),
                 ("Audit", "/auditoria/{}/relatorio"), ("Audit", "/auditoria/{}/relatorio/pdf"),
                 ("AuditFinding", "/auditoria/constatacoes/{}"), ("AuditWorkpaper", "/auditoria/papeis/{}"),
                 ("Document", "/documentos/{}"), ("Document", "/documentos/{}/ficheiro")]


def _first_id(model_name, company):
    import app.models as m
    model = getattr(m, model_name)
    if hasattr(model, "company_id"):
        return model.query.filter_by(company_id=company.id).first().id
    return model.query.join(m.Audit).filter(m.Audit.company_id == company.id).first().id


@pytest.mark.parametrize("email", ["contabilista@demo.financepro.local", "director@demo.financepro.local",
                                   "auditor.interno@demo.financepro.local", "auditor.externo@demo.financepro.local"])
def test_every_page_renders_for_each_role(client, demo, email):
    password, company = demo
    assert login(client, email, password).status_code == 302
    user = User.query.filter_by(email=email).one()
    for url in PAGES:
        r = client.get(url)
        need = next((p for prefix, p in PERMS if url.startswith(prefix)), None)
        expected = 200 if need is None or user.can(need) else 403
        assert r.status_code == expected, f"{email} {url} -> {r.status_code} (esperado {expected})"
    e = JournalEntry.query.filter_by(company_id=company.id, status="posted").first()
    assert client.get(f"/contabilidade/lancamentos/{e.id}").status_code == 200
    acc = e.lines[0].account
    assert client.get(f"/contabilidade/razao?account={acc.id}&export=csv").status_code == 200
    for model_name, pattern in DETAIL_MODELS:
        url = pattern.format(_first_id(model_name, company))
        r = client.get(url)
        need = next((p for prefix, p in PERMS if url.startswith(prefix)), None)
        expected = 200 if need is None or user.can(need) else 403
        assert r.status_code == expected, f"{email} {url} -> {r.status_code} (esperado {expected})"


def test_dashboard_api_values(client, demo):
    password, company = demo
    login(client, "contabilista@demo.financepro.local", password)
    d = client.get("/api/dashboard?start=2000-01-01&end=2100-01-01").get_json()
    assert d["kpis"]["balance_check"]["value"] == "0.00"
    assert len(d["monthly"]["revenue"]) == 12
    assert [r["label"] for r in d["risks"]] == ["Baixo", "Moderado", "Elevado", "Crítico"]
    assert {r["label"]: r["count"] for r in d["risks"]}["Elevado"] >= 1
    assert d["entries"]["pending"] == 1
    c = d["counters"]
    assert c["overdue_invoices"]["count"] >= 1 and c["audits_running"] == 1 and c["irregularities"]["count"] >= 3
    cur = client.get("/api/dashboard").get_json()  # exercício corrente
    assert cur["budget"]["labels"] and cur["cash_flow"]["in"] and cur["audit_status"] and cur["patrimony"]["assets"][0]


def test_superadmin_pages(client, demo, app):
    from tests.conftest import make_user
    make_user("root@sys.test", "superadmin")
    login(client, "root@sys.test")
    for url in ["/administracao/empresas", "/administracao/empresas/nova", "/administracao/utilizadores",
                "/administracao/utilizadores/novo", "/administracao/perfis", "/administracao/registo",
                "/administracao/registo?export=csv", "/dashboard", "/contabilidade/contas/nova", "/riscos/novo"]:
        assert client.get(url).status_code == 200, url
    # criar empresa instala o plano de contas base
    r = client.post("/administracao/empresas/nova", data={
        "name": "Nova Lda", "nuit": "123456789", "currency": "MZN", "fiscal_year_start_month": "1",
        "share_capital": "100 000,00", "install_chart": "y"})
    assert r.status_code == 302
    c = Company.query.filter_by(nuit="123456789").one()
    from app.models import Account
    assert Account.query.filter_by(company_id=c.id).count() > 40
    # NUIT inválido é rejeitado
    r = client.post("/administracao/empresas/nova", data={"name": "X", "nuit": "12", "currency": "MZN",
                                                          "fiscal_year_start_month": "1"})
    assert r.status_code == 200 and Company.query.count() == 2
    # criar utilizador com palavra-passe fraca falha; forte funciona
    role_id = __import__("app.models", fromlist=["Role"]).Role.query.filter_by(code="contabilista").one().id
    base = {"name": "Novo", "email": "novo@empresa.co.mz", "company_id": str(c.id), "roles": [str(role_id)],
            "is_active": "y"}
    client.post("/administracao/utilizadores/novo", data={**base, "password": "fraca12345"})
    assert User.query.filter_by(email="novo@empresa.co.mz").first() is None
    client.post("/administracao/utilizadores/novo", data={**base, "password": "Muito-Forte-2026"})
    assert User.query.filter_by(email="novo@empresa.co.mz").one().company_id == c.id
