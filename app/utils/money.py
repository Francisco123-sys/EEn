"""Valores monetários: sempre Decimal, nunca float."""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def to_decimal(value) -> Decimal:
    """Converte input do utilizador ('1 234,56', '1234.56', '1.234,56') em Decimal com 2 casas.

    Lança ValueError para valores inválidos.
    """
    if value is None:
        return ZERO
    if isinstance(value, Decimal):
        return value.quantize(CENT, rounding=ROUND_HALF_UP)
    if isinstance(value, int):
        return Decimal(value).quantize(CENT)
    if isinstance(value, float):
        raise TypeError("Não usar float para valores monetários.")
    text = str(value).strip().replace(" ", "").replace(" ", "").replace("MT", "").replace("MZN", "")
    if not text:
        return ZERO
    if "," in text and "." in text:
        # o separador que aparece por último é o decimal
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        result = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Valor monetário inválido: {value!r}") from exc
    if not result.is_finite():
        raise ValueError(f"Valor monetário inválido: {value!r}")
    return result.quantize(CENT, rounding=ROUND_HALF_UP)


def format_money(value, currency: str | None = "MZN", show_currency: bool = True) -> str:
    """Formato moçambicano: 1 234 567,89 MT."""
    if value is None:
        value = ZERO
    if isinstance(value, float):
        value = Decimal(str(value))
    value = Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
    sign = "-" if value < 0 else ""
    integer, frac = f"{abs(value):.2f}".split(".")
    groups = []
    while integer:
        groups.insert(0, integer[-3:])
        integer = integer[:-3]
    text = f"{sign}{' '.join(groups)},{frac}"
    if not show_currency:
        return text
    symbol = {"MZN": "MT", "USD": "US$", "EUR": "€", "ZAR": "R"}.get(currency or "MZN", currency)
    return f"{text} {symbol}"
