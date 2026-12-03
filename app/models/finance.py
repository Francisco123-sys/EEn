"""Fase 3: entidades, facturação, pagamentos, despesas, receitas, documentos e aprovações."""
import datetime as dt
from decimal import Decimal

from app.extensions import db
from app.models.core import TimestampMixin, utcnow

ZERO = Decimal("0.00")

PAYMENT_METHODS = {"cash": "Numerário", "transfer": "Transferência bancária", "cheque": "Cheque",
                   "mpesa": "M-Pesa", "emola": "e-Mola", "card": "Cartão", "other": "Outro"}


class PartnerMixin:
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    nuit = db.Column(db.String(20), index=True)
    phone = db.Column(db.String(50))
    email = db.Column(db.String(150))
    address = db.Column(db.String(300))
    bank_details = db.Column(db.String(300))
    payment_terms_days = db.Column(db.Integer, default=30, nullable=False)
    notes = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True, nullable=False)


class Client(PartnerMixin, TimestampMixin, db.Model):
    __tablename__ = "clients"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_client_code"),)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    credit_limit = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)


class Supplier(PartnerMixin, TimestampMixin, db.Model):
    __tablename__ = "suppliers"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_supplier_code"),)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)


INVOICE_TYPES = {"FT": "Factura", "FP": "Factura proforma", "NC": "Nota de crédito", "ND": "Nota de débito"}
INVOICE_STATUSES = {"draft": "Rascunho", "issued": "Emitida", "partial": "Parcialmente paga", "paid": "Paga",
                    "overdue": "Vencida", "cancelled": "Anulada"}


class Invoice(TimestampMixin, db.Model):
    __tablename__ = "invoices"
    __table_args__ = (db.UniqueConstraint("company_id", "number", name="uq_invoice_number"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id", ondelete="RESTRICT"), nullable=False, index=True)
    doc_type = db.Column(db.String(2), default="FT", nullable=False)
    number = db.Column(db.String(30))  # atribuído na emissão
    date = db.Column(db.Date, nullable=False, index=True)
    due_date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(10), default="draft", nullable=False, index=True)
    currency = db.Column(db.String(3), default="MZN", nullable=False)
    notes = db.Column(db.Text)
    related_invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"))
    subtotal = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    discount_total = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    tax_total = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    total = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    paid_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    credited_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    issued_at = db.Column(db.DateTime)
    cancelled_reason = db.Column(db.String(300))
    cancelled_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    client = db.relationship("Client")
    related = db.relationship("Invoice", remote_side=[id])
    entry = db.relationship("JournalEntry")
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    items = db.relationship("InvoiceItem", backref="invoice", cascade="all, delete-orphan",
                            order_by="InvoiceItem.position", lazy="selectin")

    @property
    def type_label(self):
        return INVOICE_TYPES.get(self.doc_type, self.doc_type)

    @property
    def balance(self) -> Decimal:
        if self.doc_type in ("FP", "NC") or self.status in ("draft", "cancelled"):
            return ZERO
        return (self.total or ZERO) - (self.paid_amount or ZERO) - (self.credited_amount or ZERO)

    @property
    def is_overdue(self):
        from app.utils.dates import today
        return self.status in ("issued", "partial") and self.doc_type in ("FT", "ND") and self.due_date < today()

    @property
    def display_status(self):
        return "overdue" if self.is_overdue else self.status

    @property
    def status_label(self):
        return INVOICE_STATUSES[self.display_status]

    @property
    def days_overdue(self):
        from app.utils.dates import today
        return (today() - self.due_date).days if self.is_overdue else 0


class InvoiceItem(db.Model):
    __tablename__ = "invoice_items"
    __table_args__ = (db.CheckConstraint("quantity > 0", name="ck_item_qty"),
                      db.CheckConstraint("unit_price >= 0", name="ck_item_price"),
                      db.CheckConstraint("discount_pct >= 0 AND discount_pct <= 100", name="ck_item_discount"))
    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.SmallInteger, default=0, nullable=False)
    description = db.Column(db.String(250), nullable=False)
    quantity = db.Column(db.Numeric(14, 3), nullable=False)
    unit_price = db.Column(db.Numeric(18, 2), nullable=False)
    discount_pct = db.Column(db.Numeric(5, 2), default=ZERO, nullable=False)
    tax_id = db.Column(db.Integer, db.ForeignKey("taxes.id", ondelete="RESTRICT"))
    tax_rate = db.Column(db.Numeric(7, 4), default=ZERO, nullable=False)
    revenue_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    net = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    discount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    tax_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    total = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)

    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="RESTRICT", name="fk_invoice_items_product"), index=True)

    product = db.relationship("Product")
    tax = db.relationship("Tax")
    revenue_account = db.relationship("Account")


class Payment(TimestampMixin, db.Model):
    __tablename__ = "payments"
    __table_args__ = (db.UniqueConstraint("company_id", "number", name="uq_payment_number"),
                      db.CheckConstraint("amount > 0", name="ck_payment_amount"))
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    number = db.Column(db.String(30), nullable=False)
    direction = db.Column(db.String(3), nullable=False)  # in (recebimento) | out (pagamento)
    date = db.Column(db.Date, nullable=False, index=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False)
    method = db.Column(db.String(10), nullable=False)
    bank_account_id = db.Column(db.Integer, db.ForeignKey("bank_accounts.id", ondelete="RESTRICT"), nullable=False)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id", ondelete="RESTRICT"), index=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id", ondelete="RESTRICT"), index=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id", ondelete="RESTRICT"), index=True)
    expense_id = db.Column(db.Integer, db.ForeignKey("expenses.id", ondelete="RESTRICT"), index=True)
    reference = db.Column(db.String(100))
    notes = db.Column(db.String(300))
    status = db.Column(db.String(10), default="valid", nullable=False)  # valid | cancelled
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    bank_account = db.relationship("BankAccount")
    client = db.relationship("Client")
    supplier = db.relationship("Supplier")
    invoice = db.relationship("Invoice", backref="payments")
    expense = db.relationship("Expense", backref="payments")
    entry = db.relationship("JournalEntry")
    created_by = db.relationship("User")

    @property
    def method_label(self):
        return PAYMENT_METHODS.get(self.method, self.method)

    @property
    def partner(self):
        return self.client or self.supplier


EXPENSE_STATUSES = {"draft": "Rascunho", "pending": "Pendente de aprovação", "approved": "Aprovada",
                    "partial": "Parcialmente paga", "paid": "Paga", "rejected": "Rejeitada"}


class Expense(TimestampMixin, db.Model):
    __tablename__ = "expenses"
    __table_args__ = (db.UniqueConstraint("company_id", "number", name="uq_expense_number"),
                      db.CheckConstraint("net >= 0 AND tax_amount >= 0", name="ck_expense_amounts"))
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    number = db.Column(db.String(30), nullable=False)
    kind = db.Column(db.String(12), default="purchase", nullable=False)  # purchase | operational
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id", ondelete="RESTRICT"), index=True)
    supplier_doc = db.Column(db.String(60))
    date = db.Column(db.Date, nullable=False, index=True)
    due_date = db.Column(db.Date, nullable=False)
    description = db.Column(db.String(300), nullable=False)
    expense_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id", ondelete="SET NULL"))
    net = db.Column(db.Numeric(18, 2), nullable=False)
    tax_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    total = db.Column(db.Numeric(18, 2), nullable=False)
    paid_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    credited_amount = db.Column(db.Numeric(18, 2), default=ZERO, server_default="0", nullable=False)  # devoluções
    status = db.Column(db.String(10), default="draft", nullable=False, index=True)
    required_approvals = db.Column(db.SmallInteger, default=1, nullable=False)
    budget_warning = db.Column(db.String(300))
    rejection_reason = db.Column(db.String(300))
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    supplier = db.relationship("Supplier")
    expense_account = db.relationship("Account")
    cost_center = db.relationship("CostCenter")
    entry = db.relationship("JournalEntry")
    created_by = db.relationship("User")

    @property
    def status_label(self):
        return EXPENSE_STATUSES.get(self.status, self.status)

    @property
    def balance(self):
        if self.status not in ("approved", "partial"):
            return ZERO
        return self.total - self.paid_amount - (self.credited_amount or ZERO)

    @property
    def is_overdue(self):
        from app.utils.dates import today
        return self.status in ("approved", "partial") and self.due_date < today()


class Revenue(TimestampMixin, db.Model):
    """Receitas sem factura (recebimentos directos, prestação de serviços pontual, outros rendimentos)."""
    __tablename__ = "revenues"
    __table_args__ = (db.UniqueConstraint("company_id", "number", name="uq_revenue_number"),
                      db.CheckConstraint("net > 0 AND tax_amount >= 0", name="ck_revenue_amounts"))
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    number = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, index=True)
    client_id = db.Column(db.Integer, db.ForeignKey("clients.id", ondelete="RESTRICT"))
    description = db.Column(db.String(300), nullable=False)
    revenue_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    bank_account_id = db.Column(db.Integer, db.ForeignKey("bank_accounts.id", ondelete="RESTRICT"), nullable=False)
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id", ondelete="SET NULL"))
    method = db.Column(db.String(10), nullable=False)
    net = db.Column(db.Numeric(18, 2), nullable=False)
    tax_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    total = db.Column(db.Numeric(18, 2), nullable=False)
    reference = db.Column(db.String(100))
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    client = db.relationship("Client")
    revenue_account = db.relationship("Account")
    bank_account = db.relationship("BankAccount")
    entry = db.relationship("JournalEntry")
    created_by = db.relationship("User")

    @property
    def method_label(self):
        return PAYMENT_METHODS.get(self.method, self.method)


class Approval(db.Model):
    """Decisões de aprovação (multi-nível) sobre qualquer operação."""
    __tablename__ = "approvals"
    __table_args__ = (db.UniqueConstraint("entity_type", "entity_id", "approver_id", "level", name="uq_approval"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_type = db.Column(db.String(30), nullable=False)
    entity_id = db.Column(db.Integer, nullable=False)
    level = db.Column(db.SmallInteger, nullable=False)
    approver_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    decision = db.Column(db.String(10), nullable=False)  # approved | rejected
    comment = db.Column(db.String(300))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    approver = db.relationship("User")


DOCUMENT_CATEGORIES = ["Factura", "Recibo", "Extracto bancário", "Contrato", "Declaração fiscal", "Comprovativo",
                       "Relatório financeiro", "Evidência de auditoria", "Papel de trabalho", "Logótipo", "Outro"]


class Document(db.Model):
    __tablename__ = "documents"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    description = db.Column(db.String(500))
    filename = db.Column(db.String(255), nullable=False)
    storage_key = db.Column(db.String(300), nullable=False, unique=True)
    mime_type = db.Column(db.String(100), nullable=False)
    size = db.Column(db.Integer, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False, index=True)
    version = db.Column(db.SmallInteger, default=1, nullable=False)
    root_id = db.Column(db.Integer, db.ForeignKey("documents.id"), index=True)  # 1.ª versão
    is_latest = db.Column(db.Boolean, default=True, nullable=False)
    entity_type = db.Column(db.String(30), index=True)
    entity_id = db.Column(db.Integer, index=True)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    uploaded_by = db.relationship("User")

    @property
    def is_previewable(self):
        return self.mime_type in ("application/pdf", "image/png", "image/jpeg", "text/plain", "text/csv")

    @property
    def size_label(self):
        return f"{self.size / 1024:.0f} KB" if self.size < 1024 * 1024 else f"{self.size / 1048576:.1f} MB"
