"""Demonstrações financeiras geradas a partir dos lançamentos contabilizados, e encerramento anual.

Classificação usada (documentada na interface, ajustável pelo plano de contas):
- Activo não corrente: contas de activo com classificação «Activos fixos»; restantes activos são correntes.
- Passivo não corrente: contas de passivo com código iniciado por «43» (empréstimos obtidos); restantes correntes.
- Fluxos de caixa (método directo): cada lançamento que movimenta caixa/bancos é classificado pela contrapartida —
  activos fixos → investimento; capital próprio ou empréstimos → financiamento; restantes → operacional.
  Transferências entre contas de tesouraria são ignoradas.
"""
import datetime as dt
from collections import defaultdict

from app.extensions import db
from app.models import Account, Company, FiscalPeriod, JournalEntry, JournalEntryLine
from app.services import accounting as acc
from app.services.accounting import AccountingError, L
from app.services.audit_service import log_action
from app.services.settings import system_account
from app.utils.money import ZERO


def _top(account):
    """Conta de 2.º nível (ou a própria, se for de 1.º nível) para agrupar linhas."""
    a = account
    while a.parent is not None and a.parent.parent is not None:
        a = a.parent
    return a


def _balances(company_id, end, start=None, exclude_closing=False):
    accounts = {a.id: a for a in Account.query.filter_by(company_id=company_id).all()}
    mv = acc.movements(company_id, start=start, end=end, exclude_closing=exclude_closing)
    return accounts, {aid: acc.signed_balance(accounts[aid], d, c) for aid, (d, c) in mv.items()}


def _group(accounts, balances, predicate):
    groups = defaultdict(lambda: ZERO)
    for aid, bal in balances.items():
        a = accounts[aid]
        if predicate(a) and bal != 0:
            top = _top(a)
            groups[(top.code, top.name)] += bal
    return sorted(groups.items())


def balance_sheet(company_id, date):
    accounts, bal = _balances(company_id, date)
    # resultado ainda não apurado (rendimentos − gastos acumulados)
    unclosed = sum((b for aid, b in bal.items() if accounts[aid].type == "revenue"), ZERO) - \
        sum((b for aid, b in bal.items() if accounts[aid].type == "expense"), ZERO)
    sections = {
        "nca": _group(accounts, bal, lambda a: a.type == "asset" and a.category == "fixed_asset"),
        "ca": _group(accounts, bal, lambda a: a.type == "asset" and a.category != "fixed_asset"),
        "equity": _group(accounts, bal, lambda a: a.type == "equity"),
        "ncl": _group(accounts, bal, lambda a: a.type == "liability" and a.code.startswith("43")),
        "cl": _group(accounts, bal, lambda a: a.type == "liability" and not a.code.startswith("43")),
    }
    totals = {k: sum((v for _, v in rows), ZERO) for k, rows in sections.items()}
    totals["equity"] += unclosed
    totals["assets"] = totals["nca"] + totals["ca"]
    totals["liabilities"] = totals["ncl"] + totals["cl"]
    totals["equity_liabilities"] = totals["equity"] + totals["liabilities"]
    return {"date": date, "sections": sections, "unclosed_result": unclosed, "totals": totals,
            "balanced": totals["assets"] == totals["equity_liabilities"]}


def income_statement(company_id, start, end):
    accounts, bal = _balances(company_id, end, start=start, exclude_closing=True)
    revenue = _group(accounts, bal, lambda a: a.type == "revenue")
    expense = _group(accounts, bal, lambda a: a.type == "expense")
    tr = sum((v for _, v in revenue), ZERO)
    # imposto sobre o rendimento separado (conta 69) para mostrar resultado antes de impostos
    income_tax = sum((v for (code, _), v in expense if code.startswith("69")), ZERO)
    te = sum((v for _, v in expense), ZERO)
    return {"start": start, "end": end, "revenue": revenue, "expense": expense, "total_revenue": tr,
            "total_expense": te, "pre_tax": tr - (te - income_tax), "income_tax": income_tax, "net": tr - te}


def cash_flow(company_id, start, end):
    accounts = {a.id: a for a in Account.query.filter_by(company_id=company_id).all()}
    cash_ids = {aid for aid, a in accounts.items() if a.category in ("cash", "bank")}
    opening = sum((d - c for aid, (d, c) in acc.movements(company_id, before=start).items() if aid in cash_ids), ZERO)
    entries = (JournalEntry.query.join(JournalEntryLine)
               .filter(JournalEntry.company_id == company_id, JournalEntry.status.in_(acc.LEDGER_STATUSES),
                       JournalEntry.date >= start, JournalEntry.date <= end, JournalEntryLine.account_id.in_(cash_ids))
               .distinct().all())
    acts = {"operating": defaultdict(lambda: ZERO), "investing": defaultdict(lambda: ZERO),
            "financing": defaultdict(lambda: ZERO)}
    for e in entries:
        cash_delta = sum((l.debit - l.credit for l in e.lines if l.account_id in cash_ids), ZERO)
        others = [l for l in e.lines if l.account_id not in cash_ids]
        if not others or cash_delta == 0:
            continue  # transferência interna
        cats = {accounts[l.account_id] for l in others}
        if any(a.category == "fixed_asset" for a in cats):
            activity = "investing"
        elif any(a.type == "equity" or a.code.startswith("43") for a in cats):
            activity = "financing"
        else:
            activity = "operating"
        # rubrica: contrapartida de maior valor
        main = max(others, key=lambda l: l.debit + l.credit)
        top = _top(accounts[main.account_id])
        label = f"{'Recebimentos' if cash_delta > 0 else 'Pagamentos'} — {top.code} {top.name}"
        acts[activity][label] += cash_delta
    result = {k: sorted(v.items(), key=lambda kv: -abs(kv[1])) for k, v in acts.items()}
    totals = {k: sum(v.values(), ZERO) for k, v in acts.items()}
    net = sum(totals.values(), ZERO)
    closing = sum((d - c for aid, (d, c) in acc.movements(company_id, end=end).items() if aid in cash_ids), ZERO)
    return {"start": start, "end": end, "activities": result, "totals": totals, "opening": opening, "net": net,
            "closing": closing, "reconciles": opening + net == closing}


def equity_changes(company_id, start, end):
    accounts = {a.id: a for a in Account.query.filter_by(company_id=company_id, type="equity").all()}
    before = acc.movements(company_id, before=start)
    during = acc.movements(company_id, start=start, end=end)
    rows = []
    for aid, a in sorted(accounts.items(), key=lambda kv: kv[1].code):
        if not a.allows_posting:
            continue
        o = acc.signed_balance(a, *before.get(aid, (ZERO, ZERO)))
        m = acc.signed_balance(a, *during.get(aid, (ZERO, ZERO)))
        if o or m:
            rows.append({"account": a, "opening": o, "movements": m, "closing": o + m})
    # resultado do período ainda não apurado
    is_ = income_statement(company_id, start, end)
    closed_in_period = sum((r["movements"] for r in rows if r["account"].code.startswith("88")), ZERO)
    prior_unclosed = balance_sheet(company_id, start - dt.timedelta(days=1))["unclosed_result"]
    unclosed_now = balance_sheet(company_id, end)["unclosed_result"]
    totals = {"opening": sum((r["opening"] for r in rows), ZERO) + prior_unclosed,
              "movements": sum((r["movements"] for r in rows), ZERO) + (unclosed_now - prior_unclosed),
              "closing": sum((r["closing"] for r in rows), ZERO) + unclosed_now}
    return {"rows": rows, "net_result": is_["net"], "prior_unclosed": prior_unclosed, "unclosed": unclosed_now,
            "closed_in_period": closed_in_period, "totals": totals}


def close_year(company: Company, user, year):
    """Apuramento do resultado: salda rendimentos e gastos do ano para a conta de resultado (88)."""
    if JournalEntry.query.filter_by(company_id=company.id, source_type="year_close", source_id=year).filter(
            JournalEntry.status == "posted").first():
        raise AccountingError(f"O exercício {year} já foi encerrado.")
    start, end = dt.date(year, 1, 1), dt.date(year, 12, 31)
    pending = JournalEntry.query.filter(JournalEntry.company_id == company.id, JournalEntry.date >= start,
                                        JournalEntry.date <= end,
                                        JournalEntry.status.in_(("draft", "pending", "approved"))).count()
    if pending:
        raise AccountingError(f"Existem {pending} lançamento(s) do exercício por contabilizar.")
    accounts = {a.id: a for a in Account.query.filter_by(company_id=company.id).all()}
    mv = acc.movements(company.id, start=start, end=end, exclude_closing=True)
    lines, net = [], ZERO
    for aid, (d, c) in mv.items():
        a = accounts[aid]
        if a.type not in ("revenue", "expense"):
            continue
        bal = d - c
        if bal > 0:
            lines.append(L(a, credit=bal))
        elif bal < 0:
            lines.append(L(a, debit=-bal))
        net += c - d
    if not lines:
        raise AccountingError("Não há rendimentos nem gastos para apurar.")
    result = system_account(company.id, "result")
    lines.append(L(result, credit=net) if net > 0 else L(result, debit=-net))
    lines = acc.compact_lines(lines)
    previous = JournalEntry.query.filter_by(company_id=company.id, source_type="year_close", source_id=year).first()
    if previous:  # exercício reaberto anteriormente: o lançamento antigo (estornado) liberta a origem
        previous.source_id = None
        db.session.flush()
    entry = acc.auto_post(company, user, end, f"Apuramento do resultado do exercício {year}", lines, "year_close",
                          year, f"ENC {year}", entry_type="closing")
    for m in range(1, 13):
        p = acc.get_period(company, dt.date(year, m, 1))
        if not p.is_closed:
            p.status, p.closed_at, p.closed_by_id = "closed", entry.posted_at, user.id
    log_action("year.close", "journal_entry", entry.id, new={"year": year, "result": net}, user=user,
               company_id=company.id)
    return entry, net


def reopen_year(company: Company, user, year, reason):
    entry = JournalEntry.query.filter_by(company_id=company.id, source_type="year_close", source_id=year,
                                         status="posted").first()
    if entry is None:
        raise AccountingError("O exercício não está encerrado.")
    if not reason or len(reason.strip()) < 10:
        raise AccountingError("Indique a justificação (mínimo 10 caracteres).")
    dec = acc.get_period(company, dt.date(year, 12, 1))
    if dec.is_closed:
        acc.reopen_period(dec, user, reason)
    acc.reverse_entry(entry, user, dt.date(year, 12, 31), f"Reabertura do exercício {year}: {reason}",
                      allow_source=True)
    log_action("year.reopen", "journal_entry", entry.id, details=reason, user=user, company_id=company.id)


def year_closed(company_id, year):
    return JournalEntry.query.filter_by(company_id=company_id, source_type="year_close", source_id=year,
                                        status="posted").first() is not None


def periods_closed_count(company_id, year):
    return FiscalPeriod.query.filter_by(company_id=company_id, year=year, status="closed").count()
