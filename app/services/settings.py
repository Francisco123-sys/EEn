"""Configurações por empresa (tabela system_settings) e mapeamento das contas usadas nas contabilizações automáticas."""
import json
from decimal import Decimal

from app.extensions import db
from app.models import Account, SystemSetting

# chave: (código por omissão, descrição)
SYSTEM_ACCOUNTS = {
    "receivable": ("41.1", "Clientes c/c"),
    "payable": ("42.1", "Fornecedores c/c"),
    "sales": ("71", "Vendas (receita por omissão nas facturas)"),
    "other_revenue": ("79", "Outros rendimentos"),
    "vat_out": ("44.4", "IVA liquidado"),
    "vat_in": ("44.3", "IVA suportado / dedutível"),
    "vat_payable": ("44.6", "IVA a pagar (apuramento)"),
    "vat_recoverable": ("44.7", "IVA a recuperar (apuramento)"),
    "irps": ("44.2", "Retenções de IRPS"),
    "inss": ("44.5", "INSS a pagar"),
    "salaries_payable": ("46", "Remunerações a pagar"),
    "salary_expense": ("63.1", "Gastos com remunerações"),
    "social_charges": ("63.2", "Encargos sobre remunerações (INSS entidade)"),
    "depreciation_expense": ("64", "Gastos de depreciação"),
    "accumulated_depreciation": ("38", "Depreciações acumuladas"),
    "fixed_assets": ("32", "Activos tangíveis"),
    "result": ("88", "Resultado líquido do período"),
    "inventory": ("26", "Mercadorias (inventário)"),
    "advances": ("47", "Adiantamentos ao pessoal"),
    "loans": ("43", "Empréstimos obtidos"),
    "interest_expense": ("68", "Gastos financeiros (juros)"),
    "cogs": ("61", "Custo das mercadorias vendidas"),
    "inventory_loss": ("65", "Perdas em inventários"),
    "opening_equity": ("59", "Contrapartida do stock inicial (resultados transitados)"),
}

DEFAULTS = {
    "expense_two_level_threshold": "100000.00",  # despesas acima deste total exigem 2 aprovações
    "overtime_multiplier": "1.50",
    "working_days_month": "22",
    "working_hours_day": "8",
    "health_weights": json.dumps({"liquidity": 20, "profitability": 15, "leverage": 15, "cash_flow": 10,
                                  "tax": 10, "budget": 10, "records": 10, "controls": 10}),
}


def get_setting(company_id, key, default=None):
    row = SystemSetting.query.filter_by(company_id=company_id, key=key).first()
    if row is not None:
        return row.value
    return DEFAULTS.get(key, default)


def set_setting(company_id, key, value):
    row = SystemSetting.query.filter_by(company_id=company_id, key=key).first()
    if row is None:
        row = SystemSetting(company_id=company_id, key=key)
        db.session.add(row)
    row.value = None if value is None else str(value)


def get_decimal(company_id, key) -> Decimal:
    return Decimal(get_setting(company_id, key))


def account_code(company_id, key) -> str:
    return get_setting(company_id, f"account.{key}", SYSTEM_ACCOUNTS[key][0])


def system_account(company_id, key) -> Account:
    from app.services.accounting import AccountingError
    code = account_code(company_id, key)
    acc = Account.query.filter_by(company_id=company_id, code=code).first()
    if acc is None or not acc.is_active or not acc.allows_posting:
        raise AccountingError(
            f"A conta do sistema «{SYSTEM_ACCOUNTS[key][1]}» ({code}) não existe, está inactiva ou é de agregação. "
            "Configure-a em Configurações › Contas do sistema.")
    return acc
