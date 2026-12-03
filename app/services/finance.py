"""Fase 3: facturação, recebimentos/pagamentos, despesas (aprovação multi-nível) e receitas.

Cada operação autorizada gera o seu lançamento através de accounting.auto_post (ligação única à origem).
"""
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func

from app.extensions import db
from app.models import (Account, Approval, BankAccount, Client, Company, CostCenter, Document, Expense, Invoice,
                        InvoiceItem, Payment, Revenue, Supplier, SupplierReturn, Tax, utcnow)
from app.services import accounting as acc
from app.services import stock as stock_svc
from app.services.accounting import AccountingError, L
from app.services.audit_service import log_action, snapshot
from app.services.notifications import notify, users_with_permission
from app.services.settings import get_decimal, system_account
from app.utils.money import ZERO, to_decimal

CENT = Decimal("0.01")


def q2(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def next_number(company, model, prefix, year):
    """Numeração sequencial por empresa, série e ano: «FT 2026/0001»."""
    db.session.query(Company).filter(Company.id == company.id).with_for_update().one()
    pattern = f"{prefix} {year}/%"
    last = (db.session.query(model.number).filter(model.company_id == company.id, model.number.like(pattern))
            .order_by(model.number.desc()).first())
    seq = int(last[0].rsplit("/", 1)[1]) + 1 if last and last[0] else 1
    return f"{prefix} {year}/{seq:04d}"


def next_partner_code(company, model, prefix):
    count = db.session.query(func.count(model.id)).filter(model.company_id == company.id).scalar() or 0
    code = f"{prefix}{count + 1:04d}"
    while model.query.filter_by(company_id=company.id, code=code).first():
        count += 1
        code = f"{prefix}{count + 1:04d}"
    return code


def tax_rate_for(tax: Tax | None, date):
    if tax is None:
        return ZERO
    if tax.valid_from > date or (tax.valid_to and tax.valid_to < date) or not tax.is_active:
        raise AccountingError(f"A taxa «{tax.name}» não está em vigor em {date:%d/%m/%Y}.")
    if tax.rate is None:
        raise AccountingError(f"A taxa «{tax.name}» não tem percentagem definida.")
    return Decimal(tax.rate)


def _check_company(obj, company, label):
    if obj is None or obj.company_id != company.id:
        raise AccountingError(f"{label} inválido(a).")
    return obj


# ================================================================ facturação

def _get_scoped(model, obj_id, company):
    return db.session.get(model, obj_id) if obj_id else None


def compute_invoice(invoice: Invoice):
    subtotal = discount_total = tax_total = ZERO
    for item in invoice.items:
        gross = q2(Decimal(item.quantity) * Decimal(item.unit_price))
        discount = q2(gross * Decimal(item.discount_pct or 0) / 100)
        net = gross - discount
        tax = q2(net * Decimal(item.tax_rate or 0) / 100)
        item.discount, item.net, item.tax_amount, item.total = discount, net, tax, net + tax
        subtotal += gross
        discount_total += discount
        tax_total += tax
    invoice.subtotal, invoice.discount_total, invoice.tax_total = subtotal, discount_total, tax_total
    invoice.total = subtotal - discount_total + tax_total


def parse_invoice_items(form):
    """Linhas repetidas: item_description, item_quantity, item_price, item_discount, item_tax, item_account."""
    cols = [form.getlist(k) for k in ("item_description", "item_quantity", "item_price", "item_discount",
                                      "item_tax", "item_account")]
    products = form.getlist("item_product")
    products += [""] * (len(cols[0]) - len(products))
    items = []
    for n, (desc, qty, price, disc, tax, account, product) in enumerate(zip(*cols, products), start=1):
        if not desc.strip() and not price.strip():
            continue
        try:
            quantity = Decimal(qty.replace(",", ".").strip() or "0")
            unit_price = to_decimal(price)
            discount = Decimal((disc or "0").replace(",", ".").strip() or "0")
        except Exception as exc:  # noqa: BLE001
            raise AccountingError(f"Linha {n}: valores numéricos inválidos.") from exc
        if not desc.strip():
            raise AccountingError(f"Linha {n}: indique a descrição.")
        if quantity <= 0 or unit_price < 0 or not (0 <= discount <= 100):
            raise AccountingError(f"Linha {n}: quantidade > 0, preço ≥ 0 e desconto entre 0 e 100%.")
        items.append({"description": desc.strip()[:250], "quantity": quantity, "unit_price": unit_price,
                      "discount_pct": discount, "tax_id": int(tax) if tax else None,
                      "revenue_account_id": int(account) if account else None,
                      "product_id": int(product) if product else None})
    if not items:
        raise AccountingError("A factura precisa de pelo menos uma linha.")
    return items


def save_invoice(company, user, invoice, client_id, doc_type, date, due_date, items, notes=None,
                 related_invoice_id=None):
    """Cria ou actualiza uma factura em rascunho."""
    if invoice is not None and invoice.status != "draft":
        raise AccountingError("Só é possível alterar documentos em rascunho.")
    client = _check_company(db.session.get(Client, client_id) if client_id else None, company, "Cliente")
    if doc_type not in ("FT", "FP", "NC", "ND"):
        raise AccountingError("Tipo de documento inválido.")
    if due_date < date:
        raise AccountingError("A data de vencimento não pode ser anterior à data do documento.")
    related = None
    if doc_type in ("NC", "ND"):
        related = _check_company(db.session.get(Invoice, related_invoice_id) if related_invoice_id else None,
                                 company, "Factura de referência")
        if related.doc_type != "FT" or related.status not in ("issued", "partial", "paid"):
            raise AccountingError("Notas de crédito/débito referem-se a uma factura emitida.")
        if related.client_id != client.id:
            raise AccountingError("A factura de referência pertence a outro cliente.")
    default_revenue = system_account(company.id, "sales")
    if invoice is None:
        invoice = Invoice(company_id=company.id, created_by_id=user.id, currency=company.currency)
        db.session.add(invoice)
    invoice.client_id, invoice.doc_type, invoice.date, invoice.due_date = client.id, doc_type, date, due_date
    invoice.notes = (notes or "").strip() or None
    invoice.related_invoice_id = related.id if related else None
    invoice.items.clear()
    db.session.flush()
    for pos, data in enumerate(items):
        tax = _check_company(db.session.get(Tax, data["tax_id"]), company, "Imposto") if data["tax_id"] else None
        account = (_check_company(db.session.get(Account, data["revenue_account_id"]), company, "Conta")
                   if data["revenue_account_id"] else default_revenue)
        if account.type != "revenue" or not account.allows_posting:
            raise AccountingError(f"A conta {account.code} não é uma conta de rendimentos de movimento.")
        product_id = data.get("product_id")
        if product_id:
            if doc_type == "ND":
                raise AccountingError("As notas de débito não movimentam produtos de stock.")
            stock_svc.get_product(company.id, product_id)
        invoice.items.append(InvoiceItem(position=pos, product_id=product_id, description=data["description"], quantity=data["quantity"],
                                         unit_price=data["unit_price"], discount_pct=data["discount_pct"],
                                         tax_id=tax.id if tax else None, tax_rate=tax_rate_for(tax, date),
                                         revenue_account_id=account.id))
    compute_invoice(invoice)
    if invoice.total <= 0:
        raise AccountingError("O total do documento tem de ser positivo.")
    if doc_type == "NC" and invoice.total > related.balance:
        raise AccountingError(f"A nota de crédito ({invoice.total}) excede o saldo em dívida da factura "
                              f"{related.number} ({related.balance}).")
    db.session.flush()
    log_action("invoice.save", "invoice", invoice.id,
               new={"type": doc_type, "client": client.name, "total": invoice.total}, user=user,
               company_id=company.id)
    return invoice


def client_open_balance(client):
    rows = Invoice.query.filter(Invoice.client_id == client.id, Invoice.doc_type.in_(("FT", "ND")),
                                Invoice.status.in_(("issued", "partial"))).all()
    return sum((i.balance for i in rows), ZERO)


def issue_invoice(invoice, user):
    if invoice.status != "draft":
        raise AccountingError("O documento já foi emitido.")
    company = db.session.get(Company, invoice.company_id)
    compute_invoice(invoice)
    warnings = []
    client = invoice.client
    if invoice.doc_type in ("FT", "ND") and client.credit_limit and client.credit_limit > 0:
        exposure = client_open_balance(client) + invoice.total
        if exposure > client.credit_limit:
            warnings.append(f"O limite de crédito do cliente ({client.credit_limit}) fica excedido "
                            f"(exposição {exposure}).")
    invoice.number = next_number(company, Invoice, invoice.doc_type, invoice.date.year)
    invoice.status = "issued"
    invoice.issued_at = utcnow()
    if invoice.doc_type != "FP":  # proformas não têm efeito contabilístico
        receivable = system_account(company.id, "receivable")
        vat_out = system_account(company.id, "vat_out")
        lines = []
        sign_debit = invoice.doc_type in ("FT", "ND")
        rev = {}
        for item in invoice.items:
            rev[item.revenue_account_id] = rev.get(item.revenue_account_id, ZERO) + item.net
        desc = f"{invoice.type_label} {invoice.number} — {client.name}"
        movements, cost = [], ZERO
        if invoice.doc_type == "FT":
            cost, movements = stock_svc.apply_sale(invoice, user)
        elif invoice.doc_type == "NC":
            cost, movements = stock_svc.apply_return(invoice, user)
        if sign_debit:
            lines.append(L(receivable, debit=invoice.total, description=client.name))
            lines += [L(aid, credit=v) for aid, v in rev.items()]
            lines.append(L(vat_out, credit=invoice.tax_total))
        else:  # nota de crédito
            lines += [L(aid, debit=v) for aid, v in rev.items()]
            lines.append(L(vat_out, debit=invoice.tax_total))
            lines.append(L(receivable, credit=invoice.total, description=client.name))
        lines += stock_svc.cost_lines(company.id, cost, returning=not sign_debit)
        entry = acc.auto_post(company, user, invoice.date, desc, lines, "invoice", invoice.id, invoice.number)
        invoice.entry_id = entry.id
        for movement in movements:
            movement.entry_id = entry.id
        if invoice.doc_type == "NC":
            related = invoice.related
            related.credited_amount = (related.credited_amount or ZERO) + invoice.total
            _refresh_invoice_status(related)
    log_action("invoice.issue", "invoice", invoice.id, new={"number": invoice.number, "total": invoice.total},
               user=user, company_id=company.id)
    return warnings


def _refresh_invoice_status(invoice):
    if invoice.status in ("draft", "cancelled") or invoice.doc_type in ("FP", "NC"):
        return
    settled = (invoice.paid_amount or ZERO) + (invoice.credited_amount or ZERO)
    invoice.status = "paid" if settled >= invoice.total else ("partial" if settled > 0 else "issued")


def cancel_invoice(invoice, user, reason, date):
    """Anulação mediante procedimento autorizado: estorna o lançamento e mantém o documento (numeração intacta)."""
    if invoice.status not in ("issued",) or (invoice.paid_amount or ZERO) > 0 or (invoice.credited_amount or ZERO) > 0:
        raise AccountingError("Só é possível anular documentos emitidos sem pagamentos nem notas de crédito. "
                              "Caso contrário, emita uma nota de crédito.")
    if not reason or len(reason.strip()) < 10:
        raise AccountingError("Indique o motivo da anulação (mínimo 10 caracteres).")
    if invoice.entry is not None:
        acc.reverse_entry(invoice.entry, user, max(date, invoice.date), f"Anulação de {invoice.number}: {reason}",
                          allow_source=True)
        stock_svc.reverse_document(invoice, user, max(date, invoice.date))
    if invoice.doc_type == "NC" and invoice.related:
        invoice.related.credited_amount -= invoice.total
        _refresh_invoice_status(invoice.related)
    invoice.status = "cancelled"
    invoice.cancelled_reason = reason.strip()[:300]
    invoice.cancelled_by_id = user.id
    log_action("invoice.cancel", "invoice", invoice.id, details=reason, user=user, company_id=invoice.company_id)


def proforma_to_invoice(proforma, user):
    if proforma.doc_type != "FP" or proforma.status != "issued":
        raise AccountingError("Só proformas emitidas podem ser convertidas.")
    company = db.session.get(Company, proforma.company_id)
    items = [{"description": i.description, "quantity": i.quantity, "unit_price": i.unit_price,
              "discount_pct": i.discount_pct, "tax_id": i.tax_id, "revenue_account_id": i.revenue_account_id,
              "product_id": i.product_id}
             for i in proforma.items]
    from app.utils.dates import today
    t = today()
    return save_invoice(company, user, None, proforma.client_id, "FT", t,
                        t + dt.timedelta(days=proforma.client.payment_terms_days), items,
                        f"Convertida da proforma {proforma.number}")


# ================================================================ recebimentos e pagamentos

def register_payment(company, user, direction, date, amount, method, bank_account_id, partner_id=None,
                     invoice_id=None, expense_id=None, reference=None, notes=None):
    amount = to_decimal(amount)
    if amount <= 0:
        raise AccountingError("O valor tem de ser positivo.")
    if direction not in ("in", "out"):
        raise AccountingError("Direcção inválida.")
    from app.models import PAYMENT_METHODS
    if method not in PAYMENT_METHODS:
        raise AccountingError("Meio de pagamento inválido.")
    bank = _check_company(db.session.get(BankAccount, bank_account_id) if bank_account_id else None, company,
                          "Conta de tesouraria")
    if not bank.is_active:
        raise AccountingError("A conta de tesouraria está inactiva.")
    payment = Payment(company_id=company.id, direction=direction, date=date, amount=amount, method=method,
                      bank_account_id=bank.id, reference=(reference or "").strip()[:100] or None,
                      notes=(notes or "").strip()[:300] or None, created_by_id=user.id)
    if direction == "in":
        invoice = None
        if invoice_id:
            invoice = _check_company(db.session.get(Invoice, invoice_id), company, "Factura")
            if invoice.doc_type not in ("FT", "ND") or invoice.status not in ("issued", "partial"):
                raise AccountingError("A factura não está em aberto.")
            if amount > invoice.balance:
                raise AccountingError(f"O valor excede o saldo em dívida ({invoice.balance}).")
            partner_id = invoice.client_id
        client = _check_company(db.session.get(Client, partner_id) if partner_id else None, company, "Cliente")
        payment.client_id, payment.invoice_id = client.id, invoice.id if invoice else None
        payment.number = next_number(company, Payment, "RC", date.year)
        lines = [L(bank.account, debit=amount), L(system_account(company.id, "receivable"), credit=amount,
                                                  description=client.name)]
        desc = f"Recebimento {payment.number} — {client.name}"
    else:
        expense = None
        if expense_id:
            expense = _check_company(db.session.get(Expense, expense_id), company, "Despesa")
            if expense.status not in ("approved", "partial"):
                raise AccountingError("Só é possível pagar despesas aprovadas.")
            if amount > expense.balance:
                raise AccountingError(f"O valor excede o saldo por pagar ({expense.balance}).")
            partner_id = expense.supplier_id
        supplier = _check_company(db.session.get(Supplier, partner_id) if partner_id else None, company,
                                  "Fornecedor")
        payment.supplier_id, payment.expense_id = supplier.id, expense.id if expense else None
        payment.number = next_number(company, Payment, "PG", date.year)
        lines = [L(system_account(company.id, "payable"), debit=amount, description=supplier.name),
                 L(bank.account, credit=amount)]
        desc = f"Pagamento {payment.number} — {supplier.name}"
    db.session.add(payment)
    db.session.flush()
    entry = acc.auto_post(company, user, date, desc, lines, "payment", payment.id, payment.reference or payment.number)
    payment.entry_id = entry.id
    if payment.invoice_id:
        payment.invoice.paid_amount = (payment.invoice.paid_amount or ZERO) + amount
        _refresh_invoice_status(payment.invoice)
    if payment.expense_id:
        payment.expense.paid_amount = (payment.expense.paid_amount or ZERO) + amount
        _refresh_expense_status(payment.expense)
    log_action("payment.create", "payment", payment.id,
               new={"number": payment.number, "amount": amount, "direction": direction}, user=user,
               company_id=company.id)
    return payment


def cancel_payment(payment, user, reason, date):
    if payment.status != "valid":
        raise AccountingError("O pagamento já está anulado.")
    if not reason or len(reason.strip()) < 10:
        raise AccountingError("Indique o motivo da anulação (mínimo 10 caracteres).")
    from app.models import BankTransaction
    if payment.entry and any(BankTransaction.query.filter_by(matched_line_id=l.id).first() for l in payment.entry.lines):
        raise AccountingError("O pagamento já está reconciliado com o extracto bancário; desfaça a reconciliação primeiro.")
    acc.reverse_entry(payment.entry, user, max(date, payment.date), f"Anulação de {payment.number}: {reason}",
                      allow_source=True)
    payment.status = "cancelled"
    if payment.invoice_id:
        payment.invoice.paid_amount -= payment.amount
        _refresh_invoice_status(payment.invoice)
    if payment.expense_id:
        payment.expense.paid_amount -= payment.amount
        _refresh_expense_status(payment.expense)
    log_action("payment.cancel", "payment", payment.id, details=reason, user=user, company_id=payment.company_id)


# ================================================================ despesas

EXPENSE_FIELDS = ("number", "supplier_id", "supplier_doc", "date", "due_date", "description", "expense_account_id",
                  "cost_center_id", "net", "tax_amount", "total", "status")


def save_expense(company, user, expense, data):
    if expense is not None and expense.status not in ("draft", "rejected"):
        raise AccountingError("Só é possível alterar despesas em rascunho ou rejeitadas.")
    account = _check_company(db.session.get(Account, data["expense_account_id"]), company, "Conta de gastos")
    if account.type not in ("expense", "asset") or not account.allows_posting:
        raise AccountingError("Escolha uma conta de gastos (ou de activo, para aquisições) de movimento.")
    supplier = None
    if data.get("supplier_id"):
        supplier = _check_company(db.session.get(Supplier, data["supplier_id"]), company, "Fornecedor")
    if data.get("cost_center_id"):
        _check_company(db.session.get(CostCenter, data["cost_center_id"]), company, "Centro de custos")
    net, tax = to_decimal(data["net"]), to_decimal(data.get("tax_amount") or 0)
    if net <= 0 or tax < 0:
        raise AccountingError("O valor líquido tem de ser positivo e o IVA não pode ser negativo.")
    if data["due_date"] < data["date"]:
        raise AccountingError("A data de vencimento não pode ser anterior à data da despesa.")
    old = snapshot(expense, EXPENSE_FIELDS) if expense else None
    if expense is None:
        expense = Expense(company_id=company.id, created_by_id=user.id,
                          number=next_number(company, Expense, "DSP", data["date"].year))
        db.session.add(expense)
    expense.kind = "purchase" if supplier else "operational"
    expense.supplier_id = supplier.id if supplier else None
    expense.supplier_doc = (data.get("supplier_doc") or "").strip()[:60] or None
    expense.date, expense.due_date = data["date"], data["due_date"]
    expense.description = data["description"].strip()[:300]
    expense.expense_account_id = account.id
    expense.cost_center_id = data.get("cost_center_id") or None
    expense.net, expense.tax_amount, expense.total = net, tax, net + tax
    expense.status = "draft"
    expense.rejection_reason = None
    db.session.flush()
    log_action("expense.update" if old else "expense.create", "expense", expense.id, old=old,
               new=snapshot(expense, EXPENSE_FIELDS), user=user, company_id=company.id)
    return expense


def expense_has_document(expense):
    return Document.query.filter_by(company_id=expense.company_id, entity_type="expense",
                                    entity_id=expense.id).first() is not None


def submit_expense(expense, user):
    if expense.status != "draft":
        raise AccountingError("Só rascunhos podem ser submetidos.")
    threshold = get_decimal(expense.company_id, "expense_two_level_threshold")
    expense.required_approvals = 2 if expense.total > threshold else 1
    from app.services.budget import budget_check
    expense.budget_warning = budget_check(expense)
    Approval.query.filter_by(entity_type="expense", entity_id=expense.id).delete()
    expense.status = "pending"
    log_action("expense.submit", "expense", expense.id,
               new={"required_approvals": expense.required_approvals, "budget_warning": expense.budget_warning},
               user=user, company_id=expense.company_id)
    notify(users_with_permission(expense.company_id, "accounting.approve"), expense.company_id,
           f"Despesa {expense.number} aguarda aprovação", f"{expense.description} — {expense.total} MT",
           f"/financas/despesas/{expense.id}", "warning", exclude_id=user.id)


def approve_expense(expense, user, comment=None):
    if expense.status != "pending":
        raise AccountingError("A despesa não está pendente de aprovação.")
    if expense.created_by_id == user.id:
        raise AccountingError("Segregação de funções: não pode aprovar uma despesa registada por si.")
    previous = Approval.query.filter_by(entity_type="expense", entity_id=expense.id, decision="approved").all()
    if any(a.approver_id == user.id for a in previous):
        raise AccountingError("Já aprovou esta despesa; o nível seguinte exige outro aprovador.")
    level = len(previous) + 1
    db.session.add(Approval(company_id=expense.company_id, entity_type="expense", entity_id=expense.id, level=level,
                            approver_id=user.id, decision="approved", comment=(comment or "")[:300] or None))
    log_action("expense.approve", "expense", expense.id, new={"level": level}, details=comment, user=user,
               company_id=expense.company_id)
    if level >= expense.required_approvals:
        company = db.session.get(Company, expense.company_id)
        lines = [L(expense.expense_account, debit=expense.net, cost_center_id=expense.cost_center_id),
                 L(system_account(company.id, "vat_in"), debit=expense.tax_amount),
                 L(system_account(company.id, "payable"), credit=expense.total,
                   description=expense.supplier.name if expense.supplier else None)]
        desc = f"Despesa {expense.number} — {expense.description}"
        entry = acc.auto_post(company, expense.created_by, expense.date, desc, lines, "expense", expense.id,
                              expense.supplier_doc or expense.number, approver=user)
        expense.entry_id = entry.id
        if expense.items:
            stock_svc.receive_purchase(expense, user, entry)
        expense.status = "approved"
        notify([expense.created_by], expense.company_id, f"Despesa {expense.number} aprovada",
               "Contabilizada e pronta para pagamento.", f"/financas/despesas/{expense.id}", "success",
               exclude_id=user.id)
    return level


def reject_expense(expense, user, reason):
    if expense.status != "pending":
        raise AccountingError("A despesa não está pendente de aprovação.")
    if not reason or not reason.strip():
        raise AccountingError("Indique o motivo da rejeição.")
    level = Approval.query.filter_by(entity_type="expense", entity_id=expense.id).count() + 1
    db.session.add(Approval(company_id=expense.company_id, entity_type="expense", entity_id=expense.id, level=level,
                            approver_id=user.id, decision="rejected", comment=reason[:300]))
    expense.status = "rejected"
    expense.rejection_reason = reason.strip()[:300]
    log_action("expense.reject", "expense", expense.id, details=reason, user=user, company_id=expense.company_id)
    notify([expense.created_by], expense.company_id, f"Despesa {expense.number} rejeitada", reason[:500],
           f"/financas/despesas/{expense.id}", "danger", exclude_id=user.id)


def _refresh_expense_status(expense):
    if expense.status not in ("approved", "partial", "paid"):
        return
    settled = (expense.paid_amount or ZERO) + (expense.credited_amount or ZERO)
    expense.status = "paid" if settled >= expense.total else ("partial" if settled > 0 else "approved")


# ================================================================ receitas sem factura

def register_revenue(company, user, data):
    account = _check_company(db.session.get(Account, data["revenue_account_id"]), company, "Conta de rendimentos")
    if account.type != "revenue" or not account.allows_posting:
        raise AccountingError("Escolha uma conta de rendimentos de movimento.")
    bank = _check_company(db.session.get(BankAccount, data["bank_account_id"]), company, "Conta de tesouraria")
    client = None
    if data.get("client_id"):
        client = _check_company(db.session.get(Client, data["client_id"]), company, "Cliente")
    net, tax = to_decimal(data["net"]), to_decimal(data.get("tax_amount") or 0)
    if net <= 0 or tax < 0:
        raise AccountingError("Valores inválidos.")
    revenue = Revenue(company_id=company.id, number=next_number(company, Revenue, "RV", data["date"].year),
                      date=data["date"], client_id=client.id if client else None,
                      description=data["description"].strip()[:300], revenue_account_id=account.id,
                      bank_account_id=bank.id, cost_center_id=data.get("cost_center_id") or None,
                      method=data["method"], net=net, tax_amount=tax, total=net + tax,
                      reference=(data.get("reference") or "").strip()[:100] or None, created_by_id=user.id)
    db.session.add(revenue)
    db.session.flush()
    lines = [L(bank.account, debit=revenue.total),
             L(account, credit=net, cost_center_id=revenue.cost_center_id),
             L(system_account(company.id, "vat_out"), credit=tax)]
    entry = acc.auto_post(company, user, revenue.date, f"Receita {revenue.number} — {revenue.description}", lines,
                          "revenue", revenue.id, revenue.reference or revenue.number)
    revenue.entry_id = entry.id
    log_action("revenue.create", "revenue", revenue.id, new={"number": revenue.number, "total": revenue.total},
               user=user, company_id=company.id)
    return revenue


# ================================================================ conta corrente e antiguidade

def partner_statement(partner, kind):
    """Extracto de conta corrente: documentos (débito) e pagamentos (crédito) com saldo acumulado."""
    rows = []
    if kind == "client":
        for inv in Invoice.query.filter(Invoice.client_id == partner.id, Invoice.status != "draft",
                                        Invoice.doc_type != "FP").all():
            if inv.status == "cancelled":
                continue
            amt = inv.total if inv.doc_type in ("FT", "ND") else -inv.total
            rows.append((inv.date, inv.number, inv.type_label, amt, f"/financas/facturas/{inv.id}"))
        for p in Payment.query.filter_by(client_id=partner.id, status="valid").all():
            rows.append((p.date, p.number, "Recebimento", -p.amount, f"/financas/pagamentos/{p.id}"))
    else:
        for e in Expense.query.filter(Expense.supplier_id == partner.id,
                                      Expense.status.in_(("approved", "partial", "paid"))).all():
            rows.append((e.date, e.supplier_doc or e.number, "Despesa", e.total, f"/financas/despesas/{e.id}"))
        for r in SupplierReturn.query.join(Expense).filter(Expense.supplier_id == partner.id).all():
            rows.append((r.date, r.expense.number, "Devolução", -r.total, f"/financas/despesas/{r.expense_id}"))
        for p in Payment.query.filter_by(supplier_id=partner.id, status="valid").all():
            rows.append((p.date, p.number, "Pagamento", -p.amount, f"/financas/pagamentos/{p.id}"))
    rows.sort(key=lambda r: (r[0], r[1]))
    balance = ZERO
    out = []
    for date, number, label, amount, link in rows:
        balance += amount
        out.append({"date": date, "number": number, "label": label, "debit": amount if amount > 0 else ZERO,
                    "credit": -amount if amount < 0 else ZERO, "balance": balance, "link": link})
    return out, balance


AGING_BUCKETS = [("current", "Não vencido", None, 0), ("1_30", "1–30 dias", 1, 30), ("31_60", "31–60 dias", 31, 60),
                 ("61_90", "61–90 dias", 61, 90), ("90p", "> 90 dias", 91, None)]


def aging(company_id, kind, ref_date):
    """Antiguidade de saldos por cliente (contas a receber) ou fornecedor (contas a pagar)."""
    if kind == "client":
        docs = [(i.client, i.due_date, i.balance) for i in Invoice.query.filter(
            Invoice.company_id == company_id, Invoice.doc_type.in_(("FT", "ND")),
            Invoice.status.in_(("issued", "partial"))).all()]
    else:
        docs = [(e.supplier, e.due_date, e.balance) for e in Expense.query.filter(
            Expense.company_id == company_id, Expense.status.in_(("approved", "partial"))).all()]
    table = {}
    totals = {b[0]: ZERO for b in AGING_BUCKETS}
    totals["total"] = ZERO
    for partner, due, bal in docs:
        if bal <= 0:
            continue
        days = (ref_date - due).days
        key = next(b[0] for b in AGING_BUCKETS if (b[2] is None and days <= 0) or (
            b[2] is not None and days >= b[2] and (b[3] is None or days <= b[3])))
        name = partner.name if partner else "(sem fornecedor)"
        row = table.setdefault(name, {**{b[0]: ZERO for b in AGING_BUCKETS}, "total": ZERO,
                                      "id": partner.id if partner else None})
        row[key] += bal
        row["total"] += bal
        totals[key] += bal
        totals["total"] += bal
    return sorted(table.items(), key=lambda kv: kv[1]["total"], reverse=True), totals
