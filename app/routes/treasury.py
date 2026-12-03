"""Fase 4: tesouraria e gestão bancária."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.forms import BankAccountForm
from app.models import Account, BankAccount, BankReconciliation, BankTransaction, CashClosing, JournalEntryLine
from app.services import accounting as acc
from app.services import treasury as svc
from app.services.accounting import AccountingError
from app.utils import choices
from app.utils.crud import Crud, register
from app.utils.dates import parse_date, today
from app.utils.export import table_response
from app.utils.money import ZERO
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("treasury", __name__, url_prefix="/tesouraria")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def _validate_bank(form, obj):
    account = db.session.get(Account, form.account_id.data)
    errors = []
    if account is None or account.company_id != g.company.id or account.category not in ("cash", "bank"):
        errors.append("A conta contabilística tem de ter a classificação «Caixa» ou «Depósitos bancários».")
    clash = scoped(BankAccount).filter(BankAccount.account_id == form.account_id.data)
    if obj is not None:
        clash = clash.filter(BankAccount.id != obj.id)
    if clash.first():
        errors.append("Essa conta contabilística já está associada a outra conta de tesouraria.")
    return errors


register(bp, Crud(
    name="banks", model=BankAccount, form_cls=BankAccountForm, title="Conta de tesouraria",
    title_plural="Contas de tesouraria", url="/contas", section="Tesouraria", icon="landmark",
    view_perm="treasury.view", manage_perm="treasury.manage", search=("name", "bank_name", "number"),
    order=lambda: [BankAccount.name], detail_endpoint="account_detail", validate=_validate_bank,
    choices={"account_id": lambda: choices.accounts(categories=["cash", "bank"])},
    help_text="Associe cada conta bancária, caixa ou carteira móvel (M-Pesa, e-Mola) a uma subconta própria do plano.",
    columns=[("Designação", "name"), ("Tipo", "kind_label"), ("Banco", "bank_name"), ("N.º", "number"),
             ("Conta", lambda b: b.account.code), ("Saldo", svc.book_balance, "money"), ("Activa", "is_active", "bool")]))


@bp.get("/")
@permission_required("treasury.view")
def index():
    banks = scoped(BankAccount).filter_by(is_active=True).order_by(BankAccount.name).all()
    balances = {b.id: svc.book_balance(b) for b in banks}
    unrec = {b.id: BankTransaction.query.filter_by(bank_account_id=b.id, matched_line_id=None).count() for b in banks}
    opening, forecast = svc.cash_forecast(g.company.id)
    closings = scoped(CashClosing).order_by(CashClosing.date.desc()).limit(10).all()
    return render_template("treasury/index.html", banks=banks, balances=balances, unrec=unrec, total=sum(balances.values(), ZERO),
                           opening=opening, forecast=forecast, closings=closings, today=today())


@bp.get("/contas/<int:obj_id>")
@permission_required("treasury.view")
def account_detail(obj_id):
    bank = get_scoped_or_404(BankAccount, obj_id)
    start = parse_date(request.args.get("start"), today().replace(day=1))
    end = parse_date(request.args.get("end"), today())
    opening, rows, d, c, closing = acc.ledger(bank.account, start, end)
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, f"movimentos-{bank.id}", f"Movimentos — {bank.name}",
                              ["Data", "Referência", "Descrição", "Entrada", "Saída", "Saldo"],
                              [(l.entry.date.strftime("%d/%m/%Y"), l.entry.reference, l.description or l.entry.description,
                                l.debit, l.credit, bal) for l, bal in rows])
    return render_template("treasury/account.html", bank=bank, start=start, end=end, opening=opening, rows=rows,
                           total_in=d, total_out=c, closing=closing,
                           closings=CashClosing.query.filter_by(bank_account_id=bank.id).order_by(
                               CashClosing.date.desc()).limit(15).all(), today=today())


@bp.post("/transferencia")
@permission_required("treasury.manage")
def transfer():
    f = request.form
    try:
        src = get_scoped_or_404(BankAccount, f.get("source_id", type=int))
        dst = get_scoped_or_404(BankAccount, f.get("dest_id", type=int))
        entry = svc.transfer(g.company, current_user, src, dst, f.get("amount"), parse_date(f.get("date"), today()),
                             f.get("description"))
        db.session.commit()
    except (AccountingError, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash(f"Movimento registado ({entry.reference}).", "success")
    return redirect(url_for("treasury.index"))


@bp.post("/contas/<int:obj_id>/fecho-caixa")
@permission_required("treasury.manage")
def cash_close(obj_id):
    bank = get_scoped_or_404(BankAccount, obj_id)
    try:
        c = svc.close_cash(bank, current_user, parse_date(request.form.get("date"), today()),
                           request.form.get("counted"), request.form.get("notes"))
        db.session.commit()
    except (AccountingError, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash(f"Fecho registado. Diferença: {c.difference}.", "warning" if c.difference else "success")
    return redirect(url_for("treasury.account_detail", obj_id=obj_id))


# ---------------------------------------------------------------- reconciliação

@bp.get("/contas/<int:obj_id>/reconciliacao")
@permission_required("treasury.view")
def reconciliation(obj_id):
    bank = get_scoped_or_404(BankAccount, obj_id)
    txs = (BankTransaction.query.filter_by(bank_account_id=bank.id)
           .order_by(BankTransaction.matched_line_id.isnot(None), BankTransaction.date.desc()).limit(300).all())
    lines = svc.unmatched_lines(bank)
    history = BankReconciliation.query.filter_by(bank_account_id=bank.id).order_by(
        BankReconciliation.date.desc()).limit(10).all()
    return render_template("treasury/reconciliation.html", bank=bank, txs=txs, lines=lines, history=history,
                           book=svc.book_balance(bank), today=today(), line_amount=svc.line_amount)


@bp.post("/contas/<int:obj_id>/importar")
@permission_required("treasury.manage")
def import_statement(obj_id):
    bank = get_scoped_or_404(BankAccount, obj_id)
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".csv"):
        flash("Seleccione um ficheiro CSV.", "danger")
        return redirect(url_for("treasury.reconciliation", obj_id=obj_id))
    try:
        content = file.read(5 * 1024 * 1024).decode("utf-8-sig")
        created, skipped, errors = svc.import_statement(bank, content)
        db.session.commit()
    except UnicodeDecodeError:
        flash("O ficheiro tem de estar em UTF-8.", "danger")
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash(f"{created} movimento(s) importado(s); {skipped} repetido(s) ignorado(s)"
              + (f"; {len(errors)} linha(s) inválida(s): {', '.join(errors[:5])}" if errors else "") + ".",
              "warning" if errors else "success")
    return redirect(url_for("treasury.reconciliation", obj_id=obj_id))


@bp.post("/contas/<int:obj_id>/reconciliacao/<action>")
@permission_required("treasury.manage")
def reconciliation_action(obj_id, action):
    bank = get_scoped_or_404(BankAccount, obj_id)
    try:
        if action == "automatica":
            n = svc.auto_match(bank, current_user)
            msg = f"{n} movimento(s) reconciliado(s) automaticamente."
        elif action in ("associar", "desassociar"):
            tx = get_scoped_or_404(BankTransaction, request.form.get("tx_id", type=int))
            if tx.bank_account_id != bank.id:
                abort(404)
            if action == "associar":
                line = db.session.get(JournalEntryLine, request.form.get("line_id", type=int))
                if line is None:
                    raise AccountingError("Seleccione o lançamento correspondente.")
                svc.match(tx, line, current_user)
                msg = "Movimento reconciliado."
            else:
                svc.unmatch(tx, current_user)
                msg = "Reconciliação desfeita."
        elif action == "fechar":
            rec = svc.reconcile(bank, current_user, parse_date(request.form.get("date"), today()),
                                request.form.get("statement_balance"), request.form.get("notes"))
            msg = f"Reconciliação registada. Diferença: {rec.difference}."
        else:
            abort(404)
        db.session.commit()
    except (AccountingError, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash(msg, "success")
    return redirect(url_for("treasury.reconciliation", obj_id=obj_id))


@bp.post("/contas/<int:obj_id>/movimento")
@permission_required("treasury.manage")
def manual_tx(obj_id):
    """Registo manual de linha de extracto (quando não há ficheiro CSV)."""
    bank = get_scoped_or_404(BankAccount, obj_id)
    content = "data;descricao;valor;referencia\n" + ";".join([
        request.form.get("date", ""), (request.form.get("description") or "").replace(";", ","),
        request.form.get("amount", ""), (request.form.get("reference") or "").replace(";", ",")])
    try:
        created, skipped, errors = svc.import_statement(bank, content)
        if errors:
            raise AccountingError("Dados inválidos.")
        db.session.commit()
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    else:
        flash("Movimento de extracto registado." if created else "Movimento já existente.", "success")
    return redirect(url_for("treasury.reconciliation", obj_id=obj_id))
