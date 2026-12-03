"""Stock e inventário: produtos, movimentos (custo médio ponderado) e linhas de compra."""
from decimal import Decimal

from app.extensions import db
from app.models.core import TimestampMixin, utcnow

ZERO = Decimal("0.00")
ZERO_Q = Decimal("0.000")

MOVEMENT_KINDS = {
    "opening": "Stock inicial", "purchase": "Compra", "sale": "Venda", "return": "Devolução de cliente",
    "sup_return": "Devolução a fornecedor",
    "damage": "Produto danificado", "count": "Acerto de inventário", "reversal": "Anulação de documento",
}


def format_qty(value) -> str:
    text = f"{Decimal(value or 0):.3f}".rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")


class Product(TimestampMixin, db.Model):
    __tablename__ = "products"
    __table_args__ = (db.UniqueConstraint("company_id", "sku", name="uq_product_sku"),
                      db.CheckConstraint("quantity >= 0", name="ck_product_qty"))
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    sku = db.Column(db.String(40), nullable=False)
    barcode = db.Column(db.String(60), index=True)
    name = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(80))
    unit = db.Column(db.String(12), default="un", nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id", ondelete="SET NULL"))
    tax_id = db.Column(db.Integer, db.ForeignKey("taxes.id", ondelete="SET NULL"))
    purchase_price = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)  # referência
    sale_price = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    min_stock = db.Column(db.Numeric(14, 3), default=ZERO_Q, nullable=False)
    # Mantidos exclusivamente pelos movimentos de stock; nunca editados em formulários.
    quantity = db.Column(db.Numeric(14, 3), default=ZERO_Q, nullable=False)
    stock_value = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    supplier = db.relationship("Supplier")
    tax = db.relationship("Tax")

    @property
    def average_cost(self) -> Decimal:
        if not self.quantity:
            return ZERO
        return (Decimal(self.stock_value) / Decimal(self.quantity)).quantize(Decimal("0.01"))

    @property
    def is_low(self) -> bool:
        return bool(self.is_active and self.min_stock and self.quantity <= self.min_stock)

    @property
    def quantity_label(self):
        return f"{format_qty(self.quantity)} {self.unit}"


class StockMovement(db.Model):
    """Registo só de inserção: as correcções fazem-se com novos movimentos."""
    __tablename__ = "stock_movements"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)
    quantity = db.Column(db.Numeric(14, 3), nullable=False)  # com sinal (+ entrada, - saída)
    value = db.Column(db.Numeric(18, 2), nullable=False)  # com sinal, ao custo
    balance_quantity = db.Column(db.Numeric(14, 3), nullable=False)
    balance_value = db.Column(db.Numeric(18, 2), nullable=False)
    source_type = db.Column(db.String(10))  # invoice | expense
    source_id = db.Column(db.Integer, index=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    notes = db.Column(db.String(300))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    product = db.relationship("Product", backref=db.backref("movements", lazy="dynamic"))
    entry = db.relationship("JournalEntry")
    created_by = db.relationship("User")

    @property
    def kind_label(self):
        return MOVEMENT_KINDS.get(self.kind, self.kind)


class ExpenseItem(db.Model):
    """Linhas de uma compra de mercadorias; o stock entra quando a despesa é aprovada."""
    __tablename__ = "expense_items"
    __table_args__ = (db.CheckConstraint("quantity > 0 AND unit_cost >= 0", name="ck_expense_item"),)
    id = db.Column(db.Integer, primary_key=True)
    expense_id = db.Column(db.Integer, db.ForeignKey("expenses.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    quantity = db.Column(db.Numeric(14, 3), nullable=False)
    unit_cost = db.Column(db.Numeric(18, 2), nullable=False)
    total = db.Column(db.Numeric(18, 2), nullable=False)

    product = db.relationship("Product")
    expense = db.relationship("Expense", backref=db.backref("items", cascade="all, delete-orphan"))
