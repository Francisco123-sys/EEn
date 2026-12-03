import csv
import io

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.forms import AccountForm
from app.models import (ACCOUNT_CATEGORIES, ACCOUNT_TYPES, ENTRY_STATUSES, Account, CostCenter, FiscalPeriod,
                        JournalEntry, JournalEntryLine)
from app.services import accounting as svc
from app.services.audit_service import log_action, snapshot
from app.services.chart_of_accounts import parent_code
from app.utils.dates import date_range, parse_date, today
from app.utils.export import csv_response
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("accounting", __name__, url_prefix="/contabilidade")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


# ================================================================ plano de contas

def _account_choices(exclude_id=None):
    accounts = scoped(Account).order_by(Account.code).all()
    return [(0, "— Nenhuma (conta de 1.º nível) —")] + [
        (a.id, f"{a.code} — {a.name}") for a in accounts if a.id != exclude_id and not a.allows_posting]


@bp.get("/contas")
@permission_required("accounting.view")
def accounts():
    q = request.args.get("q", "").strip()
    typ = request.args.get("type", "")
    query = scoped(Account)
    if q:
        query = query.filter(or_(Account.code.ilike(f"{q}%"), Account.name.ilike(f"%{q}%")))
    if typ in ACCOUNT_TYPES:
        query = query.filter(Account.type == typ)
    items = query.order_by(Account.code).all()
    if request.args.get("export") == "csv":
        return csv_response("plano-de-contas.csv", ["codigo", "designacao", "natureza", "classificacao",
                                                     "movimento", "activa"],
                            [(a.code, a.name, a.type, a.category or "", int(a.allows_posting), int(a.is_active))
                             for a in items])
    # saldos actuais das contas
    balances = {}
    for aid, (d, c) in svc.movements(g.company.id).items():
        balances[aid] = (d, c)
    return render_template("accounting/accounts.html", accounts=items, q=q, typ=typ, types=ACCOUNT_TYPES,
                           balances=balances, categories=ACCOUNT_CATEGORIES)


@bp.route("/contas/nova", methods=["GET", "POST"])
@bp.route("/contas/<int:account_id>/editar", methods=["GET", "POST"])
@permission_required("accounting.accounts")
def account_form(account_id=None):
    account = get_scoped_or_404(Account, account_id) if account_id else None
    form = AccountForm(obj=account)
    form.parent_id.choices = _account_choices(exclude_id=account_id)
    if request.method == "GET" and account:
        form.parent_id.data = account.parent_id or 0
        form.category.data = account.category or ""
    has_moves = bool(account and JournalEntryLine.query.filter_by(account_id=account.id).first())
    if form.validate_on_submit():
        code = form.code.data.strip()
        clash = scoped(Account).filter(Account.code == code)
        if account:
            clash = clash.filter(Account.id != account.id)
        if clash.first():
            form.code.errors.append("Já existe uma conta com este código.")
        elif has_moves and (code != account.code or form.type.data != account.type
                            or not form.allows_posting.data):
            flash("A conta já tem movimentos: não é possível alterar código, natureza nem torná-la de agregação.",
                  "danger")
        else:
            old = snapshot(account, ("code", "name", "type", "category", "parent_id", "allows_posting",
                                     "is_active")) if account else None
            if account is None:
                account = Account(company_id=g.company.id)
                db.session.add(account)
            account.code = code
            account.name = form.name.data.strip()
            account.type = form.type.data
            account.category = form.category.data or None
            account.parent_id = form.parent_id.data or None
            account.allows_posting = form.allows_posting.data
            account.is_active = form.is_active.data
            db.session.flush()
            log_action("account.update" if old else "account.create", "account", account.id, old=old,
                       new=snapshot(account, ("code", "name", "type", "category", "parent_id", "allows_posting",
                                              "is_active")))
            db.session.commit()
            flash(f"Conta {account.code} gravada.", "success")
            return redirect(url_for("accounting.accounts"))
    return render_template("accounting/account_form.html", form=form, account=account, has_moves=has_moves)


@bp.post("/contas/<int:account_id>/estado")
@permission_required("accounting.accounts")
def account_toggle(account_id):
    account = get_scoped_or_404(Account, account_id)
    account.is_active = not account.is_active
    log_action("account.toggle", "account", account.id, new={"is_active": account.is_active})
    db.session.commit()
    flash(f"Conta {account.code} {'activada' if account.is_active else 'desactivada'}.", "info")
    return redirect(request.referrer or url_for("accounting.accounts"))


@bp.post("/contas/importar")
@permission_required("accounting.accounts")
def accounts_import():
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".csv"):
        flash("Seleccione um ficheiro .csv.", "danger")
        return redirect(url_for("accounting.accounts"))
    try:
        content = file.read(2 * 1024 * 1024 + 1).decode("utf-8-sig")
    except UnicodeDecodeError:
        flash("O ficheiro tem de estar em UTF-8.", "danger")
        return redirect(url_for("accounting.accounts"))
    dialect = ";" if content.count(";") >= content.count(",") else ","
    reader = csv.DictReader(io.StringIO(content), delimiter=dialect)
    existing = {a.code: a for a in scoped(Account).all()}
    created, errors = 0, []
    rows = sorted(reader, key=lambda r: (r.get("codigo") or "").strip())
    for n, row in enumerate(rows, start=2):
        code = (row.get("codigo") or "").strip()
        name = (row.get("designacao") or "").strip()
        typ = (row.get("natureza") or "").strip()
        if not code or not name or typ not in ACCOUNT_TYPES:
            errors.append(f"linha {n}: código, designação ou natureza inválidos")
            continue
        if code in existing:
            continue
        pcode = parent_code(code, set(existing))
        cat = (row.get("classificacao") or "").strip()
        acc = Account(company_id=g.company.id, code=code[:20], name=name[:200], type=typ,
                      category=cat if cat in ACCOUNT_CATEGORIES and cat else None,
                      allows_posting=(row.get("movimento") or "1").strip() in ("1", "sim", "true"),
                      parent=existing.get(pcode) if pcode else None)
        db.session.add(acc)
        existing[code] = acc
        created += 1
    log_action("account.import", "account", None, new={"created": created, "errors": len(errors)})
    db.session.commit()
    flash(f"{created} conta(s) importada(s)." + (f" {len(errors)} linha(s) ignorada(s): " + "; ".join(errors[:5])
                                                 if errors else ""), "warning" if errors else "success")
    return redirect(url_for("accounting.accounts"))


# ================================================================ lançamentos

@bp.get("/lancamentos")
@permission_required("accounting.view")
def entries():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    start = parse_date(request.args.get("start"))
    end = parse_date(request.args.get("end"))
    query = scoped(JournalEntry)
    if q:
        query = query.filter(or_(JournalEntry.reference.ilike(f"%{q}%"), JournalEntry.description.ilike(f"%{q}%"),
                                 JournalEntry.document_ref.ilike(f"%{q}%")))
    if status in ENTRY_STATUSES:
        query = query.filter(JournalEntry.status == status)
    if start:
        query = query.filter(JournalEntry.date >= start)
    if end:
        query = query.filter(JournalEntry.date <= end)
    query = query.order_by(JournalEntry.date.desc(), JournalEntry.id.desc())
    if request.args.get("export") == "csv":
        return csv_response("lancamentos.csv", ["referencia", "data", "descricao", "documento", "estado",
                                                 "total_debito", "total_credito"],
                            [(e.reference, e.date.strftime("%d/%m/%Y"), e.description, e.document_ref or "",
                              e.status_label, e.total_debit, e.total_credit) for e in query.all()])
    page = query.paginate(page=request.args.get("page", 1, type=int), per_page=20, error_out=False)
    counts = dict(db.session.query(JournalEntry.status, db.func.count())
                  .filter(JournalEntry.company_id == g.company.id).group_by(JournalEntry.status).all())
    return render_template("accounting/entries.html", page=page, q=q, status=status, statuses=ENTRY_STATUSES,
                           counts=counts, start=start, end=end)


def _initial_lines(entry=None, posted=None):
    if posted is not None:
        cols = [posted.getlist(k) for k in ("line_account", "line_description", "line_debit", "line_credit",
                                            "line_cost_center")]
        return [{"account": a, "description": d, "debit": db_, "credit": cr, "cost_center": cc}
                for a, d, db_, cr, cc in zip(*cols)]
    if entry is not None:
        fmt = lambda v: f"{v:.2f}".replace(".", ",") if v else ""  # noqa: E731
        return [{"account": str(l.account_id), "description": l.description or "", "debit": fmt(l.debit),
                 "credit": fmt(l.credit), "cost_center": str(l.cost_center_id or "")} for l in entry.lines]
    return []


def _form_context(entry=None, posted=None):
    accounts = scoped(Account).filter_by(is_active=True, allows_posting=True).order_by(Account.code).all()
    ccs = scoped(CostCenter).filter_by(is_active=True).order_by(CostCenter.code).all()
    return {"accounts": accounts, "cost_centers": ccs, "entry": entry,
            "initial_lines": _initial_lines(entry, posted)}


@bp.route("/lancamentos/novo", methods=["GET", "POST"])
@bp.route("/lancamentos/<int:entry_id>/editar", methods=["GET", "POST"])
@permission_required("accounting.create")
def entry_form(entry_id=None):
    entry = get_scoped_or_404(JournalEntry, entry_id) if entry_id else None
    if entry and not entry.is_editable:
        flash("Só é possível editar lançamentos em rascunho.", "warning")
        return redirect(url_for("accounting.entry_detail", entry_id=entry.id))
    if request.method == "POST":
        date = parse_date(request.form.get("date"))
        try:
            if date is None:
                raise svc.AccountingError("Data inválida.")
            lines = svc.parse_lines(request.form)
            if entry:
                svc.update_entry(entry, current_user, date, request.form.get("description", ""), lines,
                                 request.form.get("document_ref"))
            else:
                entry = svc.create_entry(g.company, current_user, date, request.form.get("description", ""),
                                         lines, request.form.get("document_ref"))
            if request.form.get("action") == "submit":
                svc.submit_entry(entry, current_user)
            db.session.commit()
        except svc.AccountingError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            ctx = _form_context(get_scoped_or_404(JournalEntry, entry_id) if entry_id else None, request.form)
            return render_template("accounting/entry_form.html", **ctx, posted=request.form,
                                   default_date=today().isoformat()), 422
        flash(f"Lançamento {entry.reference} gravado ({entry.status_label}).", "success")
        return redirect(url_for("accounting.entry_detail", entry_id=entry.id))
    return render_template("accounting/entry_form.html", **_form_context(entry), posted=None,
                           default_date=today().isoformat())


@bp.get("/lancamentos/<int:entry_id>")
@permission_required("accounting.view")
def entry_detail(entry_id):
    entry = get_scoped_or_404(JournalEntry, entry_id)
    from app.models import AuditLog
    history = (AuditLog.query.filter_by(company_id=g.company.id, entity="journal_entry", entity_id=str(entry.id))
               .order_by(AuditLog.created_at).all()) if current_user.can("accounting.view") else []
    from app.services.documents import attachments
    return render_template("accounting/entry_detail.html", entry=entry, history=history, today=today().isoformat(),
                           documents=attachments(g.company.id, "journal_entry", entry.id), source_link=_source_link(entry))


def _source_link(entry):
    links = {"invoice": "/financas/facturas/{}", "payment": "/financas/pagamentos/{}", "expense": "/financas/despesas/{}",
             "payroll": "/salarios/folhas/{}", "salary_payment": "/salarios/folhas/{}"}
    if entry.source_type in links and entry.source_id:
        return links[entry.source_type].format(entry.source_id)
    if entry.source_type == "revenue":
        return "/financas/receitas"
    if entry.source_type in ("tax_settlement", "tax_payment"):
        return "/fiscal/"
    if entry.source_type == "depreciation":
        return "/activos/"
    return None


ACTIONS = {
    "submeter": ("accounting.create", lambda e, f: svc.submit_entry(e, current_user), "submetido para aprovação"),
    "aprovar": ("accounting.approve", lambda e, f: svc.approve_entry(e, current_user), "aprovado"),
    "rejeitar": ("accounting.approve", lambda e, f: svc.reject_entry(e, current_user, f.get("reason")),
                 "devolvido a rascunho"),
    "contabilizar": ("accounting.post", lambda e, f: svc.post_entry(e, current_user), "contabilizado"),
    "eliminar": ("accounting.create", lambda e, f: svc.delete_entry(e, current_user), "eliminado"),
}


@bp.post("/lancamentos/<int:entry_id>/<action>")
@login_required
def entry_action(entry_id, action):
    entry = get_scoped_or_404(JournalEntry, entry_id)
    if action == "estornar":
        if not current_user.can("accounting.reverse"):
            abort(403)
        try:
            date = parse_date(request.form.get("date"))
            if date is None:
                raise svc.AccountingError("Data do estorno inválida.")
            reversal = svc.reverse_entry(entry, current_user, date, request.form.get("reason", ""))
            db.session.commit()
        except svc.AccountingError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return redirect(url_for("accounting.entry_detail", entry_id=entry_id))
        flash(f"Lançamento estornado pelo {reversal.reference}.", "success")
        return redirect(url_for("accounting.entry_detail", entry_id=reversal.id))
    if action not in ACTIONS:
        abort(404)
    perm, fn, msg = ACTIONS[action]
    if not current_user.can(perm):
        abort(403)
    ref = entry.reference
    try:
        fn(entry, request.form)
        db.session.commit()
    except svc.AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("accounting.entry_detail", entry_id=entry_id))
    flash(f"Lançamento {ref} {msg}.", "success")
    if action == "eliminar":
        return redirect(url_for("accounting.entries"))
    return redirect(url_for("accounting.entry_detail", entry_id=entry_id))


# ================================================================ livros e relatórios

@bp.get("/diario")
@permission_required("accounting.view")
def journal():
    start, end = date_range(request.args, g.company)
    items = (scoped(JournalEntry).filter(JournalEntry.status.in_(svc.LEDGER_STATUSES),
                                         JournalEntry.date >= start, JournalEntry.date <= end)
             .order_by(JournalEntry.date, JournalEntry.id).all())
    if request.args.get("export") == "csv":
        rows = [(e.date.strftime("%d/%m/%Y"), e.reference, e.description, l.account.code, l.account.name,
                 l.debit, l.credit) for e in items for l in e.lines]
        return csv_response("diario.csv", ["data", "referencia", "descricao", "conta", "designacao", "debito",
                                            "credito"], rows)
    total_d = sum((e.total_debit for e in items), svc.ZERO)
    total_c = sum((e.total_credit for e in items), svc.ZERO)
    return render_template("accounting/journal.html", entries=items, start=start, end=end, total_d=total_d,
                           total_c=total_c)


@bp.get("/razao")
@permission_required("accounting.view")
def ledger():
    start, end = date_range(request.args, g.company)
    accounts = scoped(Account).filter_by(allows_posting=True).order_by(Account.code).all()
    account_id = request.args.get("account", type=int)
    account = get_scoped_or_404(Account, account_id) if account_id else None
    data = svc.ledger(account, start, end) if account else None
    if account and request.args.get("export") == "csv":
        opening, rows, *_ = data
        return csv_response(f"razao-{account.code}.csv", ["data", "referencia", "descricao", "debito", "credito",
                                                           "saldo"],
                            [("", "", "Saldo inicial", "", "", opening)] +
                            [(l.entry.date.strftime("%d/%m/%Y"), l.entry.reference, l.description or l.entry.description,
                              l.debit, l.credit, bal) for l, bal in rows])
    return render_template("accounting/ledger.html", accounts=accounts, account=account, data=data, start=start,
                           end=end)


@bp.get("/balancete")
@permission_required("accounting.view")
def trial_balance():
    start, end = date_range(request.args, g.company)
    show_all = request.args.get("all") == "1"
    rows, totals = svc.trial_balance(g.company.id, start, end, hide_empty=not show_all)
    if request.args.get("export") == "csv":
        return csv_response("balancete.csv", ["conta", "designacao", "saldo_inicial_d", "saldo_inicial_c",
                                               "debito", "credito", "saldo_d", "saldo_c"],
                            [(r.account.code, r.account.name, r.opening_debit, r.opening_credit, r.debit, r.credit,
                              r.closing_debit, r.closing_credit) for r in rows])
    return render_template("accounting/trial_balance.html", rows=rows, totals=totals, start=start, end=end,
                           show_all=show_all)


# ================================================================ períodos

@bp.get("/periodos")
@permission_required("accounting.view")
def periods():
    year = request.args.get("year", type=int) or today().year
    existing = {p.month: p for p in scoped(FiscalPeriod).filter_by(year=year).all()}
    pending = dict(db.session.query(JournalEntry.period_id, db.func.count())
                   .filter(JournalEntry.company_id == g.company.id,
                           JournalEntry.status.in_(("draft", "pending", "approved")))
                   .group_by(JournalEntry.period_id).all())
    return render_template("accounting/periods.html", year=year, existing=existing, pending=pending)


@bp.post("/periodos/<int:year>/<int:month>/<action>")
@permission_required("accounting.periods")
def period_action(year, month, action):
    import datetime as dt
    if not (1 <= month <= 12 and 2000 <= year <= 2100):
        abort(404)
    period = svc.get_period(g.company, dt.date(year, month, 1))
    try:
        if action == "encerrar":
            svc.close_period(period, current_user)
            msg = f"Período {period.label} encerrado."
        elif action == "reabrir":
            svc.reopen_period(period, current_user, request.form.get("reason", ""))
            msg = f"Período {period.label} reaberto."
        else:
            abort(404)
        db.session.commit()
        flash(msg, "success")
    except svc.AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("accounting.periods", year=year))
