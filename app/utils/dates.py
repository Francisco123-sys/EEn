import datetime as dt
from zoneinfo import ZoneInfo

MONTHS_PT = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]


def today() -> dt.date:
    try:
        return dt.datetime.now(ZoneInfo("Africa/Maputo")).date()
    except Exception:  # tzdata ausente (Windows sem o pacote)
        return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).date()


def parse_date(value, default=None):
    if not value:
        return default
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return default


def fiscal_year_start(company, ref: dt.date) -> dt.date:
    m = company.fiscal_year_start_month or 1
    year = ref.year if ref.month >= m else ref.year - 1
    return dt.date(year, m, 1)


def date_range(args, company):
    """Lê ?start=&end= ou aplica o exercício corrente (até hoje)."""
    t = today()
    start = parse_date(args.get("start"), fiscal_year_start(company, t))
    end = parse_date(args.get("end"), t)
    if end < start:
        start, end = end, start
    return start, end
