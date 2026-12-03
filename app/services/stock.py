"""Stock com inventário permanente e custo médio ponderado.

O custo é calculado pela ordem de registo dos movimentos (não pela data do documento).
Cada movimento fica ligado ao lançamento que reflecte o mesmo valor na contabilidade.
Como no resto dos serviços, o chamador faz commit/rollback.
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.extensions import db
from app.models import ExpenseItem, Invoice, Product, StockMovement, format_qty
from app.services import accounting as acc
from app.services.accounting import AccountingError, L
from app.services.audit_service import log_action
from app.services.settings import system_account
from app.utils.money import ZERO, to_decimal

CENT = Decimal("0.01")
MILLI = Decimal("0.001")


def to_quantity(value) -> Decimal:
    try:
        qty = Decimal(str(value).strip().replace(" ", "").replace(",", "."))
        if not qty.is_finite():
            raise InvalidOperation
        return qty.quantize(MILLI, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise AccountingError(f"Quantidade inválida: «{value}».") from exc


def q2(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def get_product(company_id, product_id) -> Product:
    """Produto da empresa, bloqueado (PostgreSQL) até ao fim da transacção."""
    product = (Product.query.filter_by(id=product_id, company_id=company_id)
               .with_for_update().populate_existing().first())
    if product is None:
        raise AccountingError("Produto inválido.")
    return product


def _move(product, user, date, kind, quantity, value, source_type=None, source_id=None, notes=None):
    new_qty = Decimal(product.quantity) + quantity
    new_value = Decimal(product.stock_value) + value
    if new_qty < 0:
        raise AccountingError(f"Stock insuficiente de «{product.name}»: disponível "
                              f"{format_qty(product.quantity)} {product.unit}, pedido {format_qty(-quantity)}.")
    if new_value < 0:
        raise AccountingError(f"A operação deixaria «{product.name}» com valor de stock negativo. "
                              "Corrija através de um acerto de inventário.")
    product.quantity, product.stock_value = new_qty, new_value
    movement = StockMovement(company_id=product.company_id, product_id=product.id, date=date, kind=kind,
                             quantity=quantity, value=value, balance_quantity=new_qty, balance_value=new_value,
                             source_type=source_type, source_id=source_id,
                             notes=(notes or "")[:300] or None, created_by_id=user.id)
    db.session.add(movement)
    db.session.flush()
    return movement


def _issue_cost(product, quantity) -> Decimal:
    """Custo de saída ao custo médio; a última unidade leva o resto (sem erros de arredondamento)."""
    if quantity >= product.quantity:
        return Decimal(product.stock_value)
    return q2(Decimal(product.stock_value) * quantity / Decimal(product.quantity))


# ------------------------------------------------------------------ vendas e devoluções

def apply_sale(invoice, user):
    """Saída de stock das linhas com produto. Devolve (custo total, movimentos)."""
    total, movements = ZERO, []
    for item in invoice.items:
        if not item.product_id:
            continue
        product = get_product(invoice.company_id, item.product_id)
        qty = Decimal(item.quantity)
        cost = _issue_cost(product, qty)
        movements.append(_move(product, user, invoice.date, "sale", -qty, -cost, "invoice", invoice.id))
        total += cost
    return total, movements


def _by_product(movements):
    out = {}
    for m in movements:
        qty, value = out.get(m.product_id, (Decimal(0), ZERO))
        out[m.product_id] = (qty + m.quantity, value + m.value)
    return out


def apply_return(credit_note, user):
    """Nota de crédito com produtos = devolução de mercadoria, ao custo a que saiu na factura original."""
    related_id = credit_note.related_invoice_id
    sold = _by_product(StockMovement.query.filter_by(source_type="invoice", source_id=related_id, kind="sale"))
    previous_ids = [n.id for n in Invoice.query.filter(
        Invoice.related_invoice_id == related_id, Invoice.doc_type == "NC",
        Invoice.status.notin_(("cancelled", "draft")), Invoice.id != credit_note.id)]
    returned = _by_product(StockMovement.query.filter(
        StockMovement.source_type == "invoice", StockMovement.source_id.in_(previous_ids or [0]),
        StockMovement.kind == "return"))
    total, movements = ZERO, []
    for item in credit_note.items:
        if not item.product_id:
            continue
        product = get_product(credit_note.company_id, item.product_id)
        sold_qty, sold_value = sold.get(product.id, (Decimal(0), ZERO))
        sold_qty, sold_value = -sold_qty, -sold_value
        back_qty, back_value = returned.get(product.id, (Decimal(0), ZERO))
        qty = Decimal(item.quantity)
        remaining = sold_qty - back_qty
        if qty > remaining:
            raise AccountingError(f"Devolução de «{product.name}» superior ao vendido e ainda não devolvido "
                                  f"({format_qty(remaining)}).")
        cost = sold_value - back_value if qty == remaining else q2(sold_value * qty / sold_qty)
        movements.append(_move(product, user, credit_note.date, "return", qty, cost, "invoice", credit_note.id))
        returned[product.id] = (back_qty + qty, back_value + cost)
        total += cost
    return total, movements


def cost_lines(company_id, total, returning=False):
    """Linhas do lançamento para o custo das mercadorias (vazio se a factura não movimenta stock)."""
    if total <= 0:
        return []
    cogs, inventory = system_account(company_id, "cogs"), system_account(company_id, "inventory")
    if returning:
        return [L(inventory, debit=total), L(cogs, credit=total)]
    return [L(cogs, debit=total), L(inventory, credit=total)]


def reverse_document(invoice, user, date):
    """Anulação de factura/nota de crédito: movimentos simétricos (o lançamento é estornado à parte)."""
    originals = (StockMovement.query.filter(StockMovement.source_type == "invoice",
                                            StockMovement.source_id == invoice.id,
                                            StockMovement.kind != "reversal").order_by(StockMovement.id).all())
    for m in originals:
        product = get_product(invoice.company_id, m.product_id)
        reversal = _move(product, user, date, "reversal", -m.quantity, -m.value, "invoice", invoice.id,
                         f"Anulação de {invoice.number}")
        reversal.entry_id = m.entry_id


def issue_to_supplier(company_id, user, product_id, date, quantity, return_id, reason):
    """Saída por devolução ao fornecedor, ao custo médio."""
    product = get_product(company_id, product_id)
    if quantity > product.quantity:
        raise AccountingError(f"Stock insuficiente de «{product.name}»: disponível {product.quantity_label}.")
    return _move(product, user, date, "sup_return", -quantity, -_issue_cost(product, quantity), "supret",
                 return_id, reason)


# ------------------------------------------------------------------ compras

def parse_purchase_lines(company, form):
    rows = zip(form.getlist("item_product"), form.getlist("item_quantity"), form.getlist("item_cost"))
    lines = []
    for n, (product_id, qty, cost) in enumerate(rows, start=1):
        if not product_id and not cost.strip():
            continue
        if not product_id.isdigit():
            raise AccountingError(f"Linha {n}: seleccione o produto.")
        product = get_product(company.id, int(product_id))
        quantity = to_quantity(qty or "0")
        try:
            unit_cost = to_decimal(cost)
        except ValueError as exc:
            raise AccountingError(f"Linha {n}: custo inválido.") from exc
        if quantity <= 0 or unit_cost < 0:
            raise AccountingError(f"Linha {n}: quantidade > 0 e custo ≥ 0.")
        lines.append((product, quantity, unit_cost, q2(quantity * unit_cost)))
    if not lines:
        raise AccountingError("A compra precisa de pelo menos uma linha.")
    return lines


def save_purchase(company, user, expense, header, lines):
    """Despesa na conta de inventário, com linhas de produtos. Segue o circuito normal de aprovação."""
    from app.services import finance as fin
    data = {**header, "expense_account_id": system_account(company.id, "inventory").id,
            "net": sum((line[3] for line in lines), ZERO)}
    expense = fin.save_expense(company, user, expense, data)
    expense.items.clear()
    db.session.flush()
    for product, quantity, unit_cost, total in lines:
        expense.items.append(ExpenseItem(product_id=product.id, quantity=quantity, unit_cost=unit_cost,
                                         total=total))
    db.session.flush()
    return expense


def receive_purchase(expense, user, entry):
    """Chamado na aprovação final: dá entrada em stock."""
    inventory = system_account(expense.company_id, "inventory")
    if expense.expense_account_id != inventory.id or sum((i.total for i in expense.items), ZERO) != expense.net:
        raise AccountingError("As linhas da compra não coincidem com o valor da despesa. Edite e volte a submeter.")
    for item in expense.items:
        product = get_product(expense.company_id, item.product_id)
        movement = _move(product, user, expense.date, "purchase", Decimal(item.quantity), Decimal(item.total),
                         "expense", expense.id)
        movement.entry_id = entry.id
        product.purchase_price = item.unit_cost


# ------------------------------------------------------------------ stock inicial, danos e inventário

def adjust(company, user, product_id, date, kind, quantity, unit_cost=None, notes=None):
    """kind: opening (quantidade a entrar) | damage (quantidade perdida) | count (quantidade contada)."""
    product = get_product(company.id, product_id)
    quantity = to_quantity(quantity)
    notes = (notes or "").strip()
    if quantity < 0:
        raise AccountingError("A quantidade não pode ser negativa.")
    if kind == "opening":
        if product.movements.count():
            raise AccountingError("O stock inicial só pode ser registado antes de qualquer movimento.")
        try:
            cost = to_decimal(unit_cost or 0)
        except ValueError as exc:
            raise AccountingError("Custo unitário inválido.") from exc
        if quantity == 0 or cost <= 0:
            raise AccountingError("Indique a quantidade e o custo unitário do stock inicial.")
        delta, value = quantity, q2(quantity * cost)
    elif kind == "damage":
        if quantity == 0:
            raise AccountingError("Indique a quantidade danificada.")
        if len(notes) < 5:
            raise AccountingError("Descreva o motivo da perda.")
        if quantity > product.quantity:
            raise AccountingError(f"Só existem {product.quantity_label} em stock.")
        delta, value = -quantity, -_issue_cost(product, quantity)
    elif kind == "count":
        delta = quantity - Decimal(product.quantity)
        if delta == 0:
            return None
        if delta < 0:
            value = -_issue_cost(product, -delta)
        else:
            value = q2(delta * (product.average_cost or Decimal(product.purchase_price)))
    else:
        raise AccountingError("Tipo de movimento inválido.")
    acc.require_open_period(company, date)
    movement = _move(product, user, date, kind, delta, value, notes=notes)
    amount = abs(value)
    if amount > 0:
        inventory = system_account(company.id, "inventory")
        if kind == "opening":
            counter = system_account(company.id, "opening_equity")
        elif delta > 0:
            counter = system_account(company.id, "other_revenue")
        else:
            counter = system_account(company.id, "inventory_loss")
        debit, credit = (inventory, counter) if delta > 0 else (counter, inventory)
        entry = acc.auto_post(company, user, date, f"{movement.kind_label} — {product.sku} {product.name}",
                              [L(debit, debit=amount), L(credit, credit=amount)], "stock", movement.id,
                              product.sku)
        movement.entry_id = entry.id
    log_action(f"stock.{kind}", "product", product.id, new={"quantity": delta, "value": value}, details=notes,
               user=user, company_id=company.id)
    return movement


def low_stock(company_id):
    return [p for p in Product.query.filter_by(company_id=company_id, is_active=True).order_by(Product.name)
            if p.is_low]
