"""Fase 5: demonstrações financeiras, relatórios, saúde financeira e encerramento anual."""
import datetime as dt
import json

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import JournalEntry
from app.services import health as health_svc
from app.services import statements as st
from app.services.accounting import AccountingError, movements, signed_balance
from app.services.settings import get_setting, set_setting
from app.utils.dates import date_range, today
from app.utils.export import table_response
from app.utils.money import ZERO
from app.utils.security import company_required, permission_required

bp = Blueprint("reports", __name__, url_prefix="/relatorios")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def _prior(d: dt.date):
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 29/02
        return d.replace(year=d.year - 1, day=28)


def _fmt():
    f = request.args.get("export")
    return f if f in ("csv", "xlsx", "pdf") else None


@bp.get("/")
@permission_required("reports.view")
def index():
    year = today().year
    return render_template("reports/index.html", year=year, closed=st.year_closed(g.company.id, year - 1),
                           closed_current=st.year_closed(g.company.id, year))


@bp.get("/balanco")
@permission_required("reports.view")
def balance_sheet():
    _, end = date_range(request.args, g.company)
    cur, prev = st.balance_sheet(g.company.id, end), st.balance_sheet(g.company.id, _prior(end))
    if _fmt():
        rows = []
        for key, label in (("nca", "Activo não corrente"), ("ca", "Activo corrente"), ("equity", "Capital próprio"),
                           ("ncl", "Passivo não corrente"), ("cl", "Passivo corrente")):
            prev_map = dict(prev["sections"][key])
            for k, v in cur["sections"][key]:
                rows.append((label, f"{k[0]} {k[1]}", v, prev_map.get(k, ZERO)))
            if key == "equity":
                rows.append((label, "Resultado não apurado", cur["unclosed_result"], prev["unclosed_result"]))
            rows.append((label, "TOTAL", cur["totals"][key], prev["totals"][key]))
        rows.append(("", "TOTAL DO ACTIVO", cur["totals"]["assets"], prev["totals"]["assets"]))
        rows.append(("", "TOTAL CAPITAL PRÓPRIO E PASSIVO", cur["totals"]["equity_liabilities"],
                     prev["totals"]["equity_liabilities"]))
        return table_response(_fmt(), "balanco", f"Balanço em {end:%d/%m/%Y}",
                              ["Secção", "Rubrica", f"{end:%d/%m/%Y}", f"{_prior(end):%d/%m/%Y}"], rows)
    return render_template("reports/balance_sheet.html", cur=cur, prev=prev, end=end, prior=_prior(end))


@bp.get("/resultados")
@permission_required("reports.view")
def income_statement():
    start, end = date_range(request.args, g.company)
    cur = st.income_statement(g.company.id, start, end)
    prev = st.income_statement(g.company.id, _prior(start), _prior(end))
    if _fmt():
        rows = []
        pr, pe = dict(prev["revenue"]), dict(prev["expense"])
        rows += [("Rendimentos", f"{k[0]} {k[1]}", v, pr.get(k, ZERO)) for k, v in cur["revenue"]]
        rows.append(("Rendimentos", "TOTAL", cur["total_revenue"], prev["total_revenue"]))
        rows += [("Gastos", f"{k[0]} {k[1]}", v, pe.get(k, ZERO)) for k, v in cur["expense"]]
        rows.append(("Gastos", "TOTAL", cur["total_expense"], prev["total_expense"]))
        rows.append(("", "RESULTADO LÍQUIDO", cur["net"], prev["net"]))
        return table_response(_fmt(), "demonstracao-resultados",
                              f"Demonstração de resultados {start:%d/%m/%Y}–{end:%d/%m/%Y}",
                              ["Secção", "Rubrica", "Período", "Período homólogo"], rows)
    return render_template("reports/income_statement.html", cur=cur, prev=prev, start=start, end=end)


@bp.get("/fluxos-caixa")
@permission_required("reports.view")
def cash_flow():
    start, end = date_range(request.args, g.company)
    cf = st.cash_flow(g.company.id, start, end)
    if _fmt():
        names = {"operating": "Actividades operacionais", "investing": "Actividades de investimento",
                 "financing": "Actividades de financiamento"}
        rows = [("", "Caixa e equivalentes no início", cf["opening"])]
        for k, label in names.items():
            rows += [(label, lbl, v) for lbl, v in cf["activities"][k]]
            rows.append((label, "Fluxo líquido", cf["totals"][k]))
        rows += [("", "Variação de caixa", cf["net"]), ("", "Caixa e equivalentes no fim", cf["closing"])]
        return table_response(_fmt(), "fluxos-caixa", f"Demonstração dos fluxos de caixa {start:%d/%m/%Y}–{end:%d/%m/%Y}",
                              ["Actividade", "Rubrica", "Valor"], rows)
    return render_template("reports/cash_flow.html", cf=cf, start=start, end=end)


@bp.get("/capital-proprio")
@permission_required("reports.view")
def equity():
    start, end = date_range(request.args, g.company)
    eq = st.equity_changes(g.company.id, start, end)
    if _fmt():
        rows = [(f"{r['account'].code} {r['account'].name}", r["opening"], r["movements"], r["closing"]) for r in eq["rows"]]
        rows.append(("Resultado não apurado", eq["prior_unclosed"], eq["unclosed"] - eq["prior_unclosed"], eq["unclosed"]))
        rows.append(("TOTAL", eq["totals"]["opening"], eq["totals"]["movements"], eq["totals"]["closing"]))
        return table_response(_fmt(), "alteracoes-capital-proprio", "Demonstração das alterações no capital próprio",
                              ["Componente", f"Saldo {start:%d/%m/%Y}", "Variações", f"Saldo {end:%d/%m/%Y}"], rows)
    return render_template("reports/equity.html", eq=eq, start=start, end=end)


@bp.get("/receitas-despesas")
@permission_required("reports.view")
def revenue_expense():
    start, end = date_range(request.args, g.company)
    kind = "expense" if request.args.get("tipo") == "despesas" else "revenue"
    from app.models import Account
    accounts = {a.id: a for a in Account.query.filter_by(company_id=g.company.id, type=kind)}
    cur = movements(g.company.id, start=start, end=end, exclude_closing=True)
    prev = movements(g.company.id, start=_prior(start), end=_prior(end), exclude_closing=True)
    rows = []
    for aid, a in sorted(accounts.items(), key=lambda kv: kv[1].code):
        if not a.allows_posting:
            continue
        v = signed_balance(a, *cur.get(aid, (ZERO, ZERO)))
        p = signed_balance(a, *prev.get(aid, (ZERO, ZERO)))
        if v or p:
            rows.append((a, v, p))
    total = sum((r[1] for r in rows), ZERO)
    if _fmt():
        return table_response(_fmt(), f"relatorio-{'despesas' if kind == 'expense' else 'receitas'}",
                              f"Relatório de {'despesas' if kind == 'expense' else 'receitas'}",
                              ["Conta", "Designação", "Período", "Homólogo", "% do total"],
                              [(a.code, a.name, v, p, f"{(v * 100 / total):.1f}%" if total else "") for a, v, p in rows])
    return render_template("reports/revenue_expense.html", rows=rows, total=total, kind=kind, start=start, end=end)


# ---------------------------------------------------------------- saúde financeira

@bp.route("/saude", methods=["GET", "POST"])
@permission_required("reports.view")
def health():
    if request.method == "POST":
        if not current_user.can("admin.settings"):
            flash("Sem permissão para alterar os pesos.", "danger")
        else:
            weights = {}
            for k in health_svc.COMPONENTS:
                v = request.form.get(k, type=int)
                weights[k] = max(0, min(100, v if v is not None else 0))
            if sum(weights.values()) == 0:
                flash("Pelo menos um peso tem de ser positivo.", "danger")
            else:
                set_setting(g.company.id, "health_weights", json.dumps(weights))
                db.session.commit()
                flash("Pesos actualizados.", "success")
        return redirect(url_for("reports.health"))
    ref = today()
    data = health_svc.compute(g.company.id, ref)
    return render_template("reports/health.html", data=data, band=health_svc.band(data["score"]),
                           components=health_svc.COMPONENTS, history=health_svc.history(g.company.id, 6, ref))


# ---------------------------------------------------------------- encerramento anual

@bp.post("/encerramento/<int:year>/<action>")
@permission_required("accounting.periods")
def year_close(year, action):
    try:
        if action == "encerrar":
            entry, net = st.close_year(g.company, current_user, year)
            msg = f"Exercício {year} encerrado ({entry.reference}). Resultado apurado: {net}."
        elif action == "reabrir":
            st.reopen_year(g.company, current_user, year, request.form.get("reason", ""))
            msg = f"Exercício {year} reaberto."
        else:
            return redirect(url_for("reports.index"))
        db.session.commit()
        flash(msg, "success")
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("reports.index"))
