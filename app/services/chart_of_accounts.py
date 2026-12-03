"""Modelo base de plano de contas inspirado na estrutura de classes do PGC-NIRF (Moçambique).

ATENÇÃO: é um ponto de partida. A codificação e designações devem ser revistas e
validadas por um contabilista certificado antes de utilização real.
Formato: (código, nome, tipo, categoria, conta de movimento?)
"""
from app.extensions import db
from app.models import Account

BASE_CHART = [
    ("1", "Meios monetários", "asset", "", False),
    ("11", "Caixa", "asset", "cash", True),
    ("12", "Bancos", "asset", "", False),
    ("12.1", "Depósitos à ordem", "asset", "bank", True),
    ("12.2", "Depósitos a prazo", "asset", "bank", True),
    ("2", "Inventários e activos biológicos", "asset", "", False),
    ("26", "Mercadorias", "asset", "inventory", True),
    ("3", "Investimentos de capital", "asset", "", False),
    ("32", "Activos tangíveis", "asset", "fixed_asset", True),
    ("33", "Activos intangíveis", "asset", "fixed_asset", True),
    ("38", "Depreciações acumuladas", "asset", "fixed_asset", True),
    ("4", "Contas a receber e contas a pagar", "asset", "", False),
    ("41", "Clientes", "asset", "", False),
    ("41.1", "Clientes c/c", "asset", "receivable", True),
    ("42", "Fornecedores", "liability", "", False),
    ("42.1", "Fornecedores c/c", "liability", "payable", True),
    ("43", "Empréstimos obtidos", "liability", "", True),
    ("44", "Estado", "liability", "", False),
    ("44.1", "Imposto sobre o rendimento (IRPC)", "liability", "tax", True),
    ("44.2", "Retenções de impostos (IRPS)", "liability", "tax", True),
    ("44.3", "IVA suportado", "asset", "tax", True),
    ("44.4", "IVA liquidado", "liability", "tax", True),
    ("44.5", "Segurança social (INSS)", "liability", "tax", True),
    ("44.6", "IVA a pagar (apuramento)", "liability", "tax", True),
    ("44.7", "IVA a recuperar (apuramento)", "asset", "tax", True),
    ("45", "Outros devedores e credores", "liability", "", True),
    ("46", "Pessoal - remunerações a pagar", "liability", "personnel", True),
    ("47", "Adiantamentos ao pessoal", "asset", "", True),
    ("5", "Capital próprio", "equity", "", False),
    ("51", "Capital social", "equity", "", True),
    ("55", "Reservas", "equity", "", True),
    ("59", "Resultados transitados", "equity", "", True),
    ("6", "Gastos e perdas", "expense", "", False),
    ("61", "Custo das mercadorias vendidas", "expense", "", True),
    ("62", "Fornecimentos e serviços de terceiros", "expense", "", False),
    ("62.1", "Energia e água", "expense", "", True),
    ("62.2", "Rendas e alugueres", "expense", "", True),
    ("62.3", "Comunicações", "expense", "", True),
    ("62.4", "Combustíveis", "expense", "", True),
    ("62.5", "Honorários e serviços especializados", "expense", "", True),
    ("62.9", "Outros fornecimentos e serviços", "expense", "", True),
    ("63", "Gastos com o pessoal", "expense", "", False),
    ("63.1", "Remunerações", "expense", "personnel", True),
    ("63.2", "Encargos sobre remunerações", "expense", "personnel", True),
    ("64", "Depreciações e amortizações", "expense", "", True),
    ("65", "Perdas em inventários", "expense", "", True),
    ("68", "Gastos financeiros", "expense", "", True),
    ("69", "Imposto sobre o rendimento do período", "expense", "", True),
    ("7", "Rendimentos e ganhos", "revenue", "", False),
    ("71", "Vendas", "revenue", "", True),
    ("72", "Prestação de serviços", "revenue", "", True),
    ("78", "Rendimentos financeiros", "revenue", "", True),
    ("79", "Outros rendimentos", "revenue", "", True),
    ("8", "Resultados", "equity", "", False),
    ("88", "Resultado líquido do período", "equity", "", True),
]


def parent_code(code: str, known: set[str]) -> str | None:
    """'12.1' -> '12'; '41' -> '4'; '1' -> None."""
    if "." in code:
        return code.rsplit(".", 1)[0]
    if len(code) > 1 and code[:-1] in known:
        return code[:-1]
    return None


def install_chart(company_id: int, chart=BASE_CHART):
    by_code = {a.code: a for a in Account.query.filter_by(company_id=company_id).all()}
    for code, name, typ, cat, posting in chart:
        if code in by_code:
            continue
        pcode = parent_code(code, set(by_code))
        acc = Account(company_id=company_id, code=code, name=name, type=typ, category=cat or None,
                      allows_posting=posting, parent=by_code.get(pcode) if pcode else None)
        db.session.add(acc)
        by_code[code] = acc
    db.session.flush()
    return by_code
