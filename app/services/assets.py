"""Activos fixos: cálculo e contabilização das depreciações (com recuperação de meses em falta)."""
import calendar
import datetime as dt
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from app.extensions import db
from app.models import Asset, Company, Depreciation
from app.services import accounting as acc
from app.services.accounting import AccountingError, L
from app.services.audit_service import log_action
from app.services.settings import system_account
from app.utils.money import ZERO

CENT = Decimal("0.01")


def _months(start_y, start_m, end_y, end_m):
    y, m = start_y, start_m
    while (y, m) <= (end_y, end_m):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def monthly_charge(asset: Asset, accumulated: Decimal) -> Decimal:
    depreciable = asset.acquisition_value - asset.residual_value
    remaining = depreciable - accumulated
    if remaining <= 0:
        return ZERO
    if asset.method == "declining":
        nbv = asset.acquisition_value - accumulated
        rate = Decimal(2) / Decimal(asset.useful_life_months)
        amount = nbv * rate
    else:
        amount = depreciable / Decimal(asset.useful_life_months)
    return min(amount.quantize(CENT, rounding=ROUND_HALF_UP), remaining)


def pending_charges(asset: Asset, year, month):
    """Meses por depreciar até (year, month) inclusive, a partir do mês de aquisição."""
    if asset.status == "disposed":
        return []
    done = {(d.year, d.month) for d in asset.depreciations}
    accumulated = asset.accumulated
    out = []
    for y, m in _months(asset.acquisition_date.year, asset.acquisition_date.month, year, month):
        if (y, m) in done:
            continue
        amount = monthly_charge(asset, accumulated)
        if amount <= 0:
            break
        accumulated += amount
        out.append((y, m, amount))
    return out


def run_depreciation(company: Company, user, year, month):
    source_id = year * 100 + month
    end = dt.date(year, month, calendar.monthrange(year, month)[1])
    assets = Asset.query.filter(Asset.company_id == company.id, Asset.status != "disposed",
                                Asset.acquisition_date <= end).all()
    plan = []
    for a in assets:
        for y, m, amount in pending_charges(a, year, month):
            plan.append((a, y, m, amount))
    if not plan:
        raise AccountingError("Não há depreciações por calcular até este período.")
    by_cc = defaultdict(lambda: ZERO)
    for a, _, _, amount in plan:
        by_cc[a.cost_center_id] += amount
    total = sum(by_cc.values(), ZERO)
    lines = [L(system_account(company.id, "depreciation_expense"), debit=v, cost_center_id=cc)
             for cc, v in by_cc.items()]
    lines.append(L(system_account(company.id, "accumulated_depreciation"), credit=total))
    entry = acc.auto_post(company, user, end, f"Depreciações do período {month:02d}/{year}", lines, "depreciation",
                          source_id, f"DEP {month:02d}/{year}")
    for a, y, m, amount in plan:
        # pela relação, para que o activo em memória reflicta já as novas quotas (evita dupla depreciação)
        a.depreciations.append(Depreciation(company_id=company.id, year=y, month=m, amount=amount, entry_id=entry.id))
    db.session.flush()
    log_action("asset.depreciation", "journal_entry", entry.id,
               new={"period": f"{month:02d}/{year}", "assets": len({p[0].id for p in plan}), "total": total},
               user=user, company_id=company.id)
    return entry, len(plan), total


def schedule(asset: Asset, months=None):
    """Quadro de depreciação projectado até ao fim da vida útil."""
    rows, accumulated = [], ZERO
    y, m = asset.acquisition_date.year, asset.acquisition_date.month
    for _ in range(months or asset.useful_life_months):
        amount = monthly_charge(asset, accumulated)
        if amount <= 0:
            break
        accumulated += amount
        rows.append((y, m, amount, accumulated, asset.acquisition_value - accumulated))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return rows
