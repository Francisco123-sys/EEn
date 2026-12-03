"""Núcleo contabilístico: períodos, plano de contas, lançamentos (partidas dobradas)."""
from decimal import Decimal

from app.extensions import db
from app.models.core import TimestampMixin, utcnow

ACCOUNT_TYPES = {
    "asset": "Activo",
    "liability": "Passivo",
    "equity": "Capital próprio",
    "revenue": "Rendimentos",
    "expense": "Gastos",
}
# Natureza do saldo: activos e gastos têm saldo devedor; os restantes, credor.
DEBIT_NATURE = {"asset", "expense"}

# Classificação funcional usada pelos indicadores do dashboard.
ACCOUNT_CATEGORIES = {
    "": "—",
    "cash": "Caixa",
    "bank": "Depósitos bancários",
    "receivable": "Clientes / contas a receber",
    "payable": "Fornecedores / contas a pagar",
    "tax": "Estado e outros entes públicos",
    "fixed_asset": "Activos fixos",
    "inventory": "Inventários",
    "personnel": "Pessoal",
}

ENTRY_STATUSES = {
    "draft": "Rascunho",
    "pending": "Pendente de aprovação",
    "approved": "Aprovado",
    "posted": "Contabilizado",
    "reversed": "Estornado",
}


class FiscalPeriod(TimestampMixin, db.Model):
    __tablename__ = "fiscal_periods"
    __table_args__ = (db.UniqueConstraint("company_id", "year", "month", name="uq_fiscal_period"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    year = db.Column(db.SmallInteger, nullable=False)
    month = db.Column(db.SmallInteger, nullable=False)
    status = db.Column(db.String(10), default="open", nullable=False)  # open | closed
    closed_at = db.Column(db.DateTime)
    closed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    closed_by = db.relationship("User")

    @property
    def label(self):
        return f"{self.month:02d}/{self.year}"

    @property
    def is_closed(self):
        return self.status == "closed"


class Account(TimestampMixin, db.Model):
    __tablename__ = "accounts"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_account_code"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"), index=True)
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    type = db.Column(db.String(12), nullable=False)
    category = db.Column(db.String(20))
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    # Apenas contas de movimento (folhas) recebem lançamentos.
    allows_posting = db.Column(db.Boolean, default=True, nullable=False)

    parent = db.relationship("Account", remote_side=[id], backref="children")

    @property
    def type_label(self):
        return ACCOUNT_TYPES.get(self.type, self.type)

    @property
    def debit_nature(self):
        return self.type in DEBIT_NATURE

    @property
    def level(self):
        return self.code.count(".") + 1

    def __repr__(self):
        return f"<Account {self.code} {self.name}>"


class JournalEntry(TimestampMixin, db.Model):
    __tablename__ = "journal_entries"
    __table_args__ = (
        db.UniqueConstraint("company_id", "reference", name="uq_entry_reference"),
        # Cada operação de origem (factura, pagamento, folha salarial…) gera no máximo um lançamento.
        db.UniqueConstraint("company_id", "source_type", "source_id", name="uq_entry_source"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, index=True)
    source_type = db.Column(db.String(30))
    source_id = db.Column(db.Integer)
    period_id = db.Column(db.Integer, db.ForeignKey("fiscal_periods.id", ondelete="RESTRICT"), nullable=False, index=True)
    reference = db.Column(db.String(30), nullable=False)
    date = db.Column(db.Date, nullable=False, index=True)
    description = db.Column(db.String(300), nullable=False)
    document_ref = db.Column(db.String(120))  # n.º do documento comprovativo
    status = db.Column(db.String(10), default="draft", nullable=False, index=True)
    # normal | opening | adjustment | reversal | auto (gerado por um módulo) | closing (apuramento anual)
    entry_type = db.Column(db.String(15), default="normal", nullable=False)

    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    submitted_at = db.Column(db.DateTime)
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_at = db.Column(db.DateTime)
    posted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    posted_at = db.Column(db.DateTime)
    reversal_of_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    reversal_reason = db.Column(db.String(300))

    period = db.relationship("FiscalPeriod")
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])
    posted_by = db.relationship("User", foreign_keys=[posted_by_id])
    reversal_of = db.relationship("JournalEntry", remote_side=[id], backref="reversals")
    lines = db.relationship(
        "JournalEntryLine", backref="entry", cascade="all, delete-orphan",
        order_by="JournalEntryLine.position", lazy="selectin",
    )

    @property
    def status_label(self):
        return ENTRY_STATUSES.get(self.status, self.status)

    @property
    def total_debit(self) -> Decimal:
        return sum((l.debit or Decimal("0") for l in self.lines), Decimal("0"))

    @property
    def total_credit(self) -> Decimal:
        return sum((l.credit or Decimal("0") for l in self.lines), Decimal("0"))

    @property
    def is_balanced(self) -> bool:
        return self.total_debit == self.total_credit and self.total_debit > 0

    @property
    def is_editable(self):
        return self.status == "draft"

    SOURCE_LABELS = {"invoice": "Factura", "payment": "Pagamento/recebimento", "expense": "Despesa",
                     "revenue": "Receita", "payroll": "Folha salarial", "depreciation": "Depreciações",
                     "tax_settlement": "Apuramento de IVA", "tax_payment": "Pagamento de imposto",
                     "transfer": "Transferência", "year_close": "Encerramento anual",
                     "salary_payment": "Pagamento de salários", "invoice_cancel": "Anulação de factura",
                     "stock": "Stock",
                     "advance": "Adiantamento salarial", "loan": "Empréstimo", "loan_pay": "Prestação de empréstimo",
                     "supret": "Devolução a fornecedor"}

    @property
    def source_label(self):
        return self.SOURCE_LABELS.get(self.source_type, self.source_type)


class JournalEntryLine(db.Model):
    __tablename__ = "journal_entry_lines"
    __table_args__ = (
        db.CheckConstraint("debit >= 0 AND credit >= 0", name="ck_line_non_negative"),
        db.CheckConstraint("(debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0)", name="ck_line_one_side"),
    )
    id = db.Column(db.Integer, primary_key=True)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id", ondelete="SET NULL"))
    position = db.Column(db.SmallInteger, default=0, nullable=False)
    description = db.Column(db.String(200))
    debit = db.Column(db.Numeric(18, 2), default=Decimal("0"), nullable=False)
    credit = db.Column(db.Numeric(18, 2), default=Decimal("0"), nullable=False)

    account = db.relationship("Account")
    cost_center = db.relationship("CostCenter")
