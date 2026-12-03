"""Tesouraria: saldos, transferências, importação de extractos, reconciliação, fecho de caixa e previsão."""
import csv
import datetime as dt
import hashlib
import io
from decimal import Decimal

from app.extensions import db
from app.models import (BankAccount, BankReconciliation, BankTransaction, CashClosing, Company, Expense, Invoice,
                        JournalEntry, JournalEntryLine, TaxObligation, utcnow)
from app.services import accounting as acc
from app.services.accounting import AccountingError, L
from app.services.audit_service import log_action
from app.utils.dates import parse_date, today
from app.utils.money import ZERO, to_decimal


def book_balance(bank: BankAccount, at=None):
    mv = acc.movements(bank.company_id, end=at).get(bank.account_id, (ZERO, ZERO))
    return mv[0] - mv[1]


def transfer(company, user, source: BankAccount, dest: BankAccount, amount, date, description):
    """Depósitos, levantamentos e transferências entre contas de tesouraria."""
    amount = to_decimal(amount)
    if source.id == dest.id:
        raise AccountingError("Escolha contas diferentes.")
    if amount <= 0:
        raise AccountingError("O valor tem de ser positivo.")
    for b in (source, dest):
        if b.company_id != company.id or not b.is_active:
            raise AccountingError("Conta de tesouraria inválida.")
    if book_balance(source, date) < amount:
        raise AccountingError(f"Saldo insuficiente em {source.name} ({book_balance(source, date)}).")
    desc = description or f"Transferência {source.name} → {dest.name}"
    entry = acc.auto_post(company, user, date, desc[:300], [L(dest.account, debit=amount), L(source.account, credit=amount)],
                          None, None, document_ref="TRANSFERÊNCIA")
    # Sem source_type: uma transferência errada corrige-se por estorno normal no diário.
    log_action("treasury.transfer", "journal_entry", entry.id,
               new={"from": source.name, "to": dest.name, "amount": amount}, user=user, company_id=company.id)
    return entry


def _fingerprint(date, amount, reference, description):
    raw = f"{date.isoformat()}|{amount}|{(reference or '').strip()}|{description.strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()


def import_statement(bank: BankAccount, content: str):
    """CSV com cabeçalho: data;descricao;valor[;referencia]  ou  data;descricao;debito;credito[;referencia].
    Linhas repetidas (mesma data, valor, referência e descrição) são ignoradas."""
    delimiter = ";" if content.count(";") >= content.count(",") else ","
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)
    headers = {h.strip().lower() for h in (reader.fieldnames or [])}
    if "data" not in headers or "descricao" not in headers or not ({"valor"} <= headers or {"debito", "credito"} <= headers):
        raise AccountingError("Cabeçalho inválido. Use: data;descricao;valor;referencia (ou debito;credito).")
    batch = utcnow().strftime("%Y%m%d%H%M%S")
    created = skipped = 0
    errors = []
    for n, raw in enumerate(reader, start=2):
        row = {k.strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        date = parse_date(row.get("data"))
        desc = row.get("descricao", "")
        try:
            if "valor" in row and row["valor"]:
                amount = to_decimal(row["valor"])
            else:
                amount = to_decimal(row.get("credito") or 0) - to_decimal(row.get("debito") or 0)
        except ValueError:
            amount = None
        if date is None or not desc or amount is None or amount == 0:
            errors.append(f"linha {n}")
            continue
        fp = _fingerprint(date, amount, row.get("referencia"), desc)
        if BankTransaction.query.filter_by(bank_account_id=bank.id, fingerprint=fp).first():
            skipped += 1
            continue
        db.session.add(BankTransaction(company_id=bank.company_id, bank_account_id=bank.id, date=date,
                                       description=desc[:300], reference=(row.get("referencia") or "")[:100] or None,
                                       amount=amount, fingerprint=fp, import_batch=batch))
        created += 1
    db.session.flush()
    log_action("treasury.import", "bank_account", bank.id, new={"created": created, "skipped": skipped,
                                                                 "errors": len(errors)}, company_id=bank.company_id)
    return created, skipped, errors


def unmatched_lines(bank: BankAccount, until=None):
    matched = db.session.query(BankTransaction.matched_line_id).filter(BankTransaction.matched_line_id.isnot(None))
    q = (JournalEntryLine.query.join(JournalEntry)
         .filter(JournalEntry.company_id == bank.company_id, JournalEntryLine.account_id == bank.account_id,
                 JournalEntry.status.in_(acc.LEDGER_STATUSES), ~JournalEntryLine.id.in_(matched)))
    if until:
        q = q.filter(JournalEntry.date <= until)
    return q.order_by(JournalEntry.date).all()


def line_amount(line):
    return line.debit - line.credit


def match(tx: BankTransaction, line: JournalEntryLine, user):
    if tx.matched_line_id:
        raise AccountingError("O movimento do extracto já está reconciliado.")
    bank = tx.bank_account
    if line.account_id != bank.account_id or line.entry.company_id != tx.company_id:
        raise AccountingError("O lançamento não pertence a esta conta de tesouraria.")
    if BankTransaction.query.filter_by(matched_line_id=line.id).first():
        raise AccountingError("O lançamento já está reconciliado com outro movimento.")
    if line_amount(line) != tx.amount:
        raise AccountingError(f"Valores diferentes: extracto {tx.amount}, contabilidade {line_amount(line)}.")
    tx.matched_line_id = line.id
    tx.reconciled_at = utcnow()
    tx.reconciled_by_id = user.id
    log_action("treasury.match", "bank_transaction", tx.id, new={"line": line.id, "entry": line.entry.reference},
               user=user, company_id=tx.company_id)


def unmatch(tx: BankTransaction, user):
    old = tx.matched_line_id
    tx.matched_line_id = None
    tx.reconciled_at = None
    tx.reconciled_by_id = None
    log_action("treasury.unmatch", "bank_transaction", tx.id, old={"line": old}, user=user, company_id=tx.company_id)


def auto_match(bank: BankAccount, user, window_days=5):
    """Associa movimentos do extracto a lançamentos com o mesmo valor e data próxima (±window_days)."""
    lines = unmatched_lines(bank)
    count = 0
    for tx in (BankTransaction.query.filter_by(bank_account_id=bank.id, matched_line_id=None)
               .order_by(BankTransaction.date).all()):
        candidates = [l for l in lines if line_amount(l) == tx.amount
                      and abs((l.entry.date - tx.date).days) <= window_days]
        if not candidates:
            continue
        # preferir a mesma referência, depois a data mais próxima
        candidates.sort(key=lambda l: (0 if tx.reference and tx.reference in (l.entry.document_ref or "") else 1,
                                       abs((l.entry.date - tx.date).days)))
        match(tx, candidates[0], user)
        lines.remove(candidates[0])
        count += 1
    return count


def reconcile(bank: BankAccount, user, date, statement_balance, notes=None):
    statement_balance = to_decimal(statement_balance)
    book = book_balance(bank, date)
    unrec_book = sum((line_amount(l) for l in unmatched_lines(bank, date)), ZERO)
    unrec_bank = sum((t.amount for t in BankTransaction.query.filter(
        BankTransaction.bank_account_id == bank.id, BankTransaction.matched_line_id.is_(None),
        BankTransaction.date <= date)), ZERO)
    # Saldo do extracto ajustado = saldo contabilístico − lançamentos ainda não no banco + movimentos ainda não lançados
    difference = statement_balance - (book - unrec_book + unrec_bank)
    rec = BankReconciliation(company_id=bank.company_id, bank_account_id=bank.id, date=date,
                             statement_balance=statement_balance, book_balance=book, unreconciled_book=unrec_book,
                             unreconciled_bank=unrec_bank, difference=difference, notes=(notes or "")[:500] or None,
                             created_by_id=user.id)
    db.session.add(rec)
    db.session.flush()
    log_action("treasury.reconcile", "bank_reconciliation", rec.id,
               new={"statement": statement_balance, "book": book, "difference": difference}, user=user,
               company_id=bank.company_id)
    return rec


def close_cash(bank: BankAccount, user, date, counted, notes=None):
    if bank.kind != "cash":
        raise AccountingError("O fecho diário aplica-se a caixas.")
    if CashClosing.query.filter_by(bank_account_id=bank.id, date=date).first():
        raise AccountingError("Já existe fecho para esta caixa nesta data.")
    counted = to_decimal(counted)
    book = book_balance(bank, date)
    closing = CashClosing(company_id=bank.company_id, bank_account_id=bank.id, date=date, book_balance=book,
                          counted=counted, difference=counted - book, notes=(notes or "")[:500] or None,
                          closed_by_id=user.id)
    db.session.add(closing)
    db.session.flush()
    log_action("treasury.cash_close", "cash_closing", closing.id,
               new={"book": book, "counted": counted, "difference": counted - book}, user=user,
               company_id=bank.company_id)
    return closing


def cash_forecast(company_id, weeks=13):
    """Previsão semanal: saldo actual + recebimentos esperados (facturas em aberto) − pagamentos previstos
    (despesas aprovadas por pagar e obrigações fiscais pendentes). Valores vencidos entram na 1.ª semana."""
    t = today()
    banks = BankAccount.query.filter_by(company_id=company_id, is_active=True).all()
    opening = sum((book_balance(b) for b in banks), ZERO)
    buckets = [{"start": t + dt.timedelta(weeks=i), "in": ZERO, "out": ZERO} for i in range(weeks)]

    def bucket(due):
        idx = max(0, (due - t).days // 7)
        return buckets[idx] if idx < weeks else None

    for inv in Invoice.query.filter(Invoice.company_id == company_id, Invoice.doc_type.in_(("FT", "ND")),
                                    Invoice.status.in_(("issued", "partial"))):
        b = bucket(inv.due_date)
        if b:
            b["in"] += inv.balance
    for exp in Expense.query.filter(Expense.company_id == company_id, Expense.status.in_(("approved", "partial"))):
        b = bucket(exp.due_date)
        if b:
            b["out"] += exp.balance
    for ob in TaxObligation.query.filter_by(company_id=company_id, status="pending"):
        b = bucket(ob.due_date)
        if b:
            b["out"] += ob.amount
    balance = opening
    for b in buckets:
        balance += b["in"] - b["out"]
        b["balance"] = balance
    return opening, buckets
