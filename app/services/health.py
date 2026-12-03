"""Indicador informativo de saúde financeira (0–100).

Cada componente devolve uma pontuação 0–100 ou None («sem dados»). A pontuação global é a média ponderada dos
componentes com dados, e só é apresentada se houver pelo menos 4 componentes e 50% do peso total com dados.
Não é uma notação de crédito nem substitui a análise de um profissional.
"""
import calendar
import datetime as dt
import json
from decimal import Decimal

from app.models import (Budget, InternalControl, Irregularity, JournalEntry, TaxObligation)
from app.services import accounting as acc
from app.services.settings import get_setting
from app.utils.money import ZERO

COMPONENTS = {
    "liquidity": ("Liquidez", "Activo corrente ÷ passivo corrente. 0,5 → 0 pontos; ≥ 2,0 → 100.",
                  "Balanço (lançamentos contabilizados)"),
    "profitability": ("Rentabilidade", "Margem líquida dos últimos 12 meses. ≤ −5% → 0; ≥ 20% → 100.",
                      "Demonstração de resultados"),
    "leverage": ("Endividamento", "Passivo ÷ activo. ≥ 100% → 0; ≤ 30% → 100.", "Balanço"),
    "cash_flow": ("Fluxo de caixa", "Fluxo operacional de 12 meses ÷ receitas. ≤ 0 → 0; ≥ 10% → 100.",
                  "Demonstração dos fluxos de caixa"),
    "tax": ("Cumprimento fiscal", "% de obrigações vencidas nos últimos 12 meses pagas até ao prazo.",
            "Obrigações fiscais"),
    "budget": ("Cumprimento orçamental", "% de rubricas de gastos do orçamento aprovado dentro do pro-rata (+10%).",
               "Orçamento aprovado do ano"),
    "records": ("Qualidade dos registos", "% de lançamentos contabilizados com documento comprovativo.",
                "Diário (lançamentos manuais e automáticos)"),
    "controls": ("Controlos internos", "100 − penalizações por indícios abertos (crítico 25, elevado 10, moderado 4, "
                 "baixo 1) e controlos ineficazes (10).", "Irregularidades e controlos internos"),
}


def _clamp(x):
    return max(0, min(100, int(round(x))))


def _scale(value, low, high):
    return _clamp((value - low) / (high - low) * 100)


def compute(company_id, ref: dt.date):
    from app.services.budget import execution
    from app.services.statements import balance_sheet, cash_flow, income_statement
    start12 = ref - dt.timedelta(days=365)
    bs = balance_sheet(company_id, ref)
    t = bs["totals"]
    results = {}

    # liquidez
    cl, ca = t["cl"], t["ca"]
    if ca == 0 and cl == 0:
        results["liquidity"] = (None, "Sem activos ou passivos correntes")
    else:
        ratio = (ca / cl) if cl else Decimal(99)
        results["liquidity"] = (_scale(float(ratio), 0.5, 2.0), f"Rácio {ratio:.2f}" if cl else "Sem passivo corrente")
    # rentabilidade
    is_ = income_statement(company_id, start12, ref)
    if is_["total_revenue"] <= 0:
        results["profitability"] = (None, "Sem receitas nos últimos 12 meses")
        revenue = ZERO
    else:
        revenue = is_["total_revenue"]
        margin = is_["net"] / revenue
        results["profitability"] = (_scale(float(margin), -0.05, 0.20), f"Margem {margin * 100:.1f}%")
    # endividamento
    if t["assets"] <= 0:
        results["leverage"] = (None, "Sem activos")
    else:
        lev = t["liabilities"] / t["assets"]
        results["leverage"] = (_scale(1 - float(lev), 0, 0.7), f"Passivo/activo {lev * 100:.1f}%")
    # fluxo de caixa
    cf = cash_flow(company_id, start12, ref)
    if revenue <= 0 or not any(cf["activities"].values()):
        results["cash_flow"] = (None, "Sem movimentos de caixa ou receitas")
    else:
        r = cf["totals"]["operating"] / revenue
        from app.utils.money import format_money
        results["cash_flow"] = (_scale(float(r), 0, 0.10), f"Operacional {format_money(cf['totals']['operating'])}")
    # cumprimento fiscal
    obs = TaxObligation.query.filter(TaxObligation.company_id == company_id, TaxObligation.due_date <= ref,
                                     TaxObligation.due_date >= start12, TaxObligation.status != "cancelled").all()
    if not obs:
        results["tax"] = (None, "Sem obrigações vencidas no período")
    else:
        ok = sum(1 for o in obs if o.status == "paid" and o.paid_at and o.paid_at <= o.due_date)
        results["tax"] = (_clamp(ok * 100 / len(obs)), f"{ok}/{len(obs)} pagas a tempo")
    # orçamento
    budget = Budget.query.filter_by(company_id=company_id, year=ref.year, status="approved").first()
    rows = [r for r in execution(budget, ref)[0] if r["kind"] == "expense"] if budget else []
    if not rows:
        results["budget"] = (None, "Sem orçamento aprovado")
    else:
        ok = sum(1 for r in rows if r["alert"] == "ok")
        results["budget"] = (_clamp(ok * 100 / len(rows)), f"{ok}/{len(rows)} rubricas dentro do previsto")
    # qualidade dos registos
    entries = JournalEntry.query.filter(JournalEntry.company_id == company_id, JournalEntry.status == "posted",
                                        JournalEntry.date <= ref, JournalEntry.date >= start12).all()
    if len(entries) < 5:
        results["records"] = (None, "Menos de 5 lançamentos")
    else:
        ok = sum(1 for e in entries if e.document_ref and e.total_debit == e.total_credit)
        results["records"] = (_clamp(ok * 100 / len(entries)), f"{ok}/{len(entries)} com documento")
    # controlos
    irr = Irregularity.query.filter(Irregularity.company_id == company_id,
                                    Irregularity.status.in_(("open", "analysis", "confirmed"))).all()
    controls = InternalControl.query.filter_by(company_id=company_id).all()
    ever_ran = Irregularity.query.filter_by(company_id=company_id).first() is not None
    if not controls and not ever_ran:
        results["controls"] = (None, "Sem controlos registados nem detecção executada")
    else:
        penalty = sum({"critical": 25, "high": 10, "moderate": 4, "low": 1}[i.risk_level] for i in irr)
        penalty += 10 * sum(1 for c in controls if c.effectiveness == "ineffective")
        results["controls"] = (_clamp(100 - penalty), f"{len(irr)} indício(s) aberto(s)")

    weights = json.loads(get_setting(company_id, "health_weights"))
    available = {k: v for k, v in results.items() if v[0] is not None}
    total_w = sum(weights.get(k, 0) for k in COMPONENTS)
    avail_w = sum(weights.get(k, 0) for k in available)
    score = None
    if len(available) >= 4 and total_w and avail_w * 2 >= total_w:
        score = _clamp(sum(results[k][0] * weights.get(k, 0) for k in available) / avail_w)
    return {"score": score, "components": results, "weights": weights, "available_weight": avail_w,
            "total_weight": total_w}


def band(score):
    if score is None:
        return "none", "Dados insuficientes"
    if score >= 75:
        return "good", "Saudável"
    if score >= 50:
        return "fair", "Atenção"
    return "poor", "Fragilidade"


def history(company_id, months=6, ref=None):
    from app.utils.dates import today
    ref = ref or today()
    out = []
    y, m = ref.year, ref.month
    for _ in range(months):
        end = dt.date(y, m, calendar.monthrange(y, m)[1])
        end = min(end, ref)
        out.append((f"{m:02d}/{y}", compute(company_id, end)["score"]))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(out))
