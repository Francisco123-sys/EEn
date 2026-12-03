"""Recuperação de palavra-passe, assistente, verificação agendada, perfil Funcionário e entrada Vercel."""

from app.models import User
from app.services import assistant, password_reset
from tests.conftest import PASSWORD, login, make_user, posted_entry


def configure_mail(app, monkeypatch):
    sent = []
    app.config.update(SMTP_HOST="smtp.test", MAIL_FROM="sistema@a.test", APP_BASE_URL="https://app.test")
    monkeypatch.setattr(password_reset, "send_mail", lambda to, subject, body: sent.append((to, body)))
    return sent


def test_password_reset_link_works_once(app, setup, client, monkeypatch):
    sent = configure_mail(app, monkeypatch)
    r = client.post("/recuperar", data={"email": "contabilista@a.test"}, headers={"Host": "atacante.test"})
    assert r.status_code == 302 and len(sent) == 1
    link = next(l for l in sent[0][1].splitlines() if l.startswith("https://"))
    assert link.startswith("https://app.test/redefinir/")
    path = link.removeprefix("https://app.test")
    assert client.get(path).status_code == 200
    client.post(path, data={"new": "fraca", "confirm": "fraca"})
    user = User.query.filter_by(email="contabilista@a.test").one()
    assert user.check_password(PASSWORD)
    client.post(path, data={"new": "Nova-Palavra-456", "confirm": "Nova-Palavra-456"})
    assert user.check_password("Nova-Palavra-456")
    assert client.get(path).status_code == 302  # já não serve
    assert client.get("/redefinir/adulterado").status_code == 302


def test_password_reset_does_not_reveal_accounts_and_is_limited(app, setup, client, monkeypatch):
    sent = configure_mail(app, monkeypatch)
    assert client.post("/recuperar", data={"email": "ninguem@a.test"}).status_code == 302
    assert sent == []
    for _ in range(6):
        client.post("/recuperar", data={"email": "contabilista@a.test"})
    assert len(sent) == password_reset.MAX_REQUESTS


def test_password_reset_without_smtp_explains(client):
    assert "não está configurado" in client.get("/recuperar").get_data(as_text=True)


def test_assistant_answers_from_company_data_and_respects_permissions(setup, client):
    from app.utils.dates import today
    a = setup["a"]
    posted_entry(a, setup["acc"], setup["dir"], date=today(), amount=1000)
    answer = assistant.ask(a, setup["acc"], "Qual foi o lucro da empresa nos últimos três meses?")
    assert "1 000,00" in answer["text"].replace(chr(160), " ") and "3 meses" in answer["text"]
    assert "0,00" in assistant.ask(setup["b"], setup["acc_b"], "lucro")["text"]
    worker = make_user("funcionario@a.test", "funcionario", a)
    assert assistant.ask(a, worker, "lucro")["title"] == "Sem permissão"
    login(client, "contabilista@a.test")
    for question in assistant.SUGGESTIONS + ["xyz", ""]:
        assert client.get("/assistente", query_string={"q": question}).status_code == 200, question


def test_employee_role_cannot_approve_or_adjust_stock(setup, client):
    make_user("funcionario@a.test", "funcionario", setup["a"])
    login(client, "funcionario@a.test")
    assert client.get("/stock/").status_code == 200
    assert client.get("/stock/produtos/novo").status_code == 403
    assert client.get("/stock/inventario").status_code == 403
    assert client.get("/relatorios/").status_code == 403
    assert client.get("/contabilidade/lancamentos").status_code == 403


def test_cron_requires_secret(app, setup, client):
    assert client.get("/cron/checks").status_code == 404
    app.config["CRON_SECRET"] = "segredo-de-teste"
    assert client.get("/cron/checks").status_code == 403
    r = client.get("/cron/checks", headers={"Authorization": "Bearer segredo-de-teste"})
    assert r.status_code == 200 and r.get_json()["companies"] == 2
