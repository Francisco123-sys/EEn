"""Fase 4: tesouraria, gestão fiscal, salários, activos fixos e orçamento."""
from decimal import Decimal

from app.extensions import db
from app.models.core import TimestampMixin, utcnow

ZERO = Decimal("0.00")

# ------------------------------------------------------------------ tesouraria

BANK_KINDS = {"bank": "Conta bancária", "cash": "Caixa", "mobile": "Carteira móvel"}


class BankAccount(TimestampMixin, db.Model):
    __tablename__ = "bank_accounts"
    __table_args__ = (db.UniqueConstraint("company_id", "account_id", name="uq_bank_ledger_account"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(150), nullable=False)
    kind = db.Column(db.String(10), default="bank", nullable=False)
    bank_name = db.Column(db.String(150))
    number = db.Column(db.String(60))  # NIB / IBAN / n.º de carteira
    currency = db.Column(db.String(3), default="MZN", nullable=False)
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    account = db.relationship("Account")

    @property
    def kind_label(self):
        return BANK_KINDS.get(self.kind, self.kind)


class BankTransaction(db.Model):
    """Linha de extracto bancário (importada ou registada manualmente)."""
    __tablename__ = "bank_transactions"
    __table_args__ = (db.UniqueConstraint("bank_account_id", "fingerprint", name="uq_bank_tx_fingerprint"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    bank_account_id = db.Column(db.Integer, db.ForeignKey("bank_accounts.id", ondelete="CASCADE"), nullable=False,
                                index=True)
    date = db.Column(db.Date, nullable=False, index=True)
    description = db.Column(db.String(300), nullable=False)
    reference = db.Column(db.String(100))
    amount = db.Column(db.Numeric(18, 2), nullable=False)  # positivo = entrada
    fingerprint = db.Column(db.String(64), nullable=False)
    import_batch = db.Column(db.String(40))
    matched_line_id = db.Column(db.Integer, db.ForeignKey("journal_entry_lines.id", ondelete="SET NULL"),
                                unique=True)
    reconciled_at = db.Column(db.DateTime)
    reconciled_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    bank_account = db.relationship("BankAccount")
    matched_line = db.relationship("JournalEntryLine")

    @property
    def is_reconciled(self):
        return self.matched_line_id is not None


class BankReconciliation(db.Model):
    __tablename__ = "bank_reconciliations"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    bank_account_id = db.Column(db.Integer, db.ForeignKey("bank_accounts.id", ondelete="CASCADE"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    statement_balance = db.Column(db.Numeric(18, 2), nullable=False)
    book_balance = db.Column(db.Numeric(18, 2), nullable=False)
    unreconciled_book = db.Column(db.Numeric(18, 2), nullable=False)
    unreconciled_bank = db.Column(db.Numeric(18, 2), nullable=False)
    difference = db.Column(db.Numeric(18, 2), nullable=False)
    notes = db.Column(db.String(500))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    bank_account = db.relationship("BankAccount")
    created_by = db.relationship("User")


class CashClosing(db.Model):
    __tablename__ = "cash_closings"
    __table_args__ = (db.UniqueConstraint("bank_account_id", "date", name="uq_cash_closing"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    bank_account_id = db.Column(db.Integer, db.ForeignKey("bank_accounts.id", ondelete="CASCADE"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    book_balance = db.Column(db.Numeric(18, 2), nullable=False)
    counted = db.Column(db.Numeric(18, 2), nullable=False)
    difference = db.Column(db.Numeric(18, 2), nullable=False)
    notes = db.Column(db.String(500))
    closed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    bank_account = db.relationship("BankAccount")
    closed_by = db.relationship("User")


# ------------------------------------------------------------------ fiscal

TAX_KINDS = {"IVA": "IVA", "IRPC": "IRPC", "IRPS": "IRPS (retenção salarial)", "INSS_EMP": "INSS — trabalhador",
             "INSS_ER": "INSS — entidade empregadora", "RET": "Retenção na fonte", "OTHER": "Outro imposto"}


class Tax(TimestampMixin, db.Model):
    """Imposto ou taxa configurável, com vigência. NUNCA usar sem validação profissional (is_validated)."""
    __tablename__ = "taxes"
    __table_args__ = (db.UniqueConstraint("company_id", "code", "valid_from", name="uq_tax_code_validity"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    kind = db.Column(db.String(10), nullable=False)
    rate = db.Column(db.Numeric(7, 4))  # percentagem, ex.: 16.0000
    # Escalões progressivos: [{"up_to": "20000.00" | null, "rate": "10", "deduction": "0"}]
    brackets = db.Column(db.JSON)
    valid_from = db.Column(db.Date, nullable=False)
    valid_to = db.Column(db.Date)
    due_day = db.Column(db.SmallInteger)  # dia do mês seguinte para pagamento
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"))
    is_validated = db.Column(db.Boolean, default=False, nullable=False)
    validated_by = db.Column(db.String(150))
    legal_reference = db.Column(db.String(300))
    notes = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    account = db.relationship("Account")

    @property
    def kind_label(self):
        return TAX_KINDS.get(self.kind, self.kind)


OBLIGATION_STATUSES = {"pending": "Pendente", "paid": "Paga", "overdue": "Vencida", "cancelled": "Anulada"}


class TaxObligation(TimestampMixin, db.Model):
    __tablename__ = "tax_obligations"
    __table_args__ = (db.UniqueConstraint("company_id", "source_type", "source_id", "tax_id",
                                          name="uq_obligation_source"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    tax_id = db.Column(db.Integer, db.ForeignKey("taxes.id", ondelete="RESTRICT"), nullable=False)
    description = db.Column(db.String(300), nullable=False)
    period_year = db.Column(db.SmallInteger, nullable=False)
    period_month = db.Column(db.SmallInteger)
    due_date = db.Column(db.Date, nullable=False, index=True)
    amount = db.Column(db.Numeric(18, 2), nullable=False)
    status = db.Column(db.String(10), default="pending", nullable=False)
    paid_at = db.Column(db.Date)
    payment_reference = db.Column(db.String(100))
    source_type = db.Column(db.String(30))
    source_id = db.Column(db.Integer)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    payment_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    details = db.Column(db.JSON)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))

    tax = db.relationship("Tax")

    @property
    def display_status(self):
        from app.utils.dates import today
        if self.status == "pending" and self.due_date < today():
            return "overdue"
        return self.status

    @property
    def status_label(self):
        return OBLIGATION_STATUSES[self.display_status]

    @property
    def paid_late(self):
        return self.status == "paid" and self.paid_at and self.paid_at > self.due_date


# ------------------------------------------------------------------ salários

CONTRACT_TYPES = {"indeterminate": "Prazo indeterminado", "fixed": "Prazo certo", "service": "Prestação de serviços"}


class Employee(TimestampMixin, db.Model):
    __tablename__ = "employees"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_employee_code"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    nuit = db.Column(db.String(20))
    inss_number = db.Column(db.String(30))
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id", ondelete="SET NULL"))
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id", ondelete="SET NULL"))
    position = db.Column(db.String(120), nullable=False)
    contract_type = db.Column(db.String(15), default="indeterminate", nullable=False)
    hire_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)
    base_salary = db.Column(db.Numeric(18, 2), nullable=False)
    allowances = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    dependents = db.Column(db.SmallInteger, default=0, nullable=False)
    bank_details = db.Column(db.String(200))
    email = db.Column(db.String(150))
    phone = db.Column(db.String(50))
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    department = db.relationship("Department")
    cost_center = db.relationship("CostCenter")

    @property
    def contract_label(self):
        return CONTRACT_TYPES.get(self.contract_type, self.contract_type)


PAYROLL_STATUSES = {"draft": "Em preparação", "approved": "Aprovada", "posted": "Contabilizada", "paid": "Paga"}


class Payroll(TimestampMixin, db.Model):
    __tablename__ = "payrolls"
    __table_args__ = (db.UniqueConstraint("company_id", "year", "month", name="uq_payroll_period"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    year = db.Column(db.SmallInteger, nullable=False)
    month = db.Column(db.SmallInteger, nullable=False)
    status = db.Column(db.String(10), default="draft", nullable=False)
    gross_total = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    net_total = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    employer_total = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_at = db.Column(db.DateTime)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    payment_entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    calc_warnings = db.Column(db.JSON)

    items = db.relationship("PayrollItem", backref="payroll", cascade="all, delete-orphan", lazy="selectin",
                            order_by="PayrollItem.id")
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])

    @property
    def label(self):
        return f"{self.month:02d}/{self.year}"

    @property
    def status_label(self):
        return PAYROLL_STATUSES.get(self.status, self.status)


class PayrollItem(db.Model):
    __tablename__ = "payroll_items"
    __table_args__ = (db.UniqueConstraint("payroll_id", "employee_id", name="uq_payroll_employee"),)
    id = db.Column(db.Integer, primary_key=True)
    payroll_id = db.Column(db.Integer, db.ForeignKey("payrolls.id", ondelete="CASCADE"), nullable=False, index=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    base_salary = db.Column(db.Numeric(18, 2), nullable=False)
    allowances = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    overtime_hours = db.Column(db.Numeric(8, 2), default=ZERO, nullable=False)
    overtime_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    absence_days = db.Column(db.Numeric(6, 2), default=ZERO, nullable=False)
    absence_deduction = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    other_deductions = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    advance_deduction = db.Column(db.Numeric(18, 2), default=ZERO, server_default="0", nullable=False)
    gross = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    inss_employee = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    irps = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    net = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    inss_employer = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)

    employee = db.relationship("Employee")


# ------------------------------------------------------------------ activos fixos

ASSET_CATEGORIES = ["Computadores", "Veículos", "Edifícios", "Equipamentos", "Mobiliário", "Máquinas", "Outros"]
ASSET_STATUSES = {"active": "Em uso", "maintenance": "Em manutenção", "disposed": "Abatido"}
DEPRECIATION_METHODS = {"straight_line": "Linha recta (quotas constantes)",
                        "declining": "Quotas degressivas (saldo decrescente)"}


class Asset(TimestampMixin, db.Model):
    __tablename__ = "assets"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_asset_code"),
                      db.CheckConstraint("acquisition_value > 0", name="ck_asset_value"),
                      db.CheckConstraint("useful_life_months > 0", name="ck_asset_life"))
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(30), nullable=False)
    acquisition_date = db.Column(db.Date, nullable=False)
    acquisition_value = db.Column(db.Numeric(18, 2), nullable=False)
    useful_life_months = db.Column(db.Integer, nullable=False)
    method = db.Column(db.String(15), default="straight_line", nullable=False)
    residual_value = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    location = db.Column(db.String(150))
    responsible = db.Column(db.String(150))
    status = db.Column(db.String(12), default="active", nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id", ondelete="SET NULL"))
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id", ondelete="SET NULL"))
    notes = db.Column(db.Text)

    supplier = db.relationship("Supplier")
    cost_center = db.relationship("CostCenter")
    depreciations = db.relationship("Depreciation", backref="asset", order_by="(Depreciation.year, Depreciation.month)",
                                    cascade="all, delete-orphan", lazy="selectin")

    @property
    def accumulated(self):
        return sum((d.amount for d in self.depreciations), ZERO)

    @property
    def net_book_value(self):
        return self.acquisition_value - self.accumulated

    @property
    def status_label(self):
        return ASSET_STATUSES.get(self.status, self.status)

    @property
    def method_label(self):
        return DEPRECIATION_METHODS.get(self.method, self.method)

    @property
    def depreciated_pct(self):
        base = self.acquisition_value - self.residual_value
        return int(self.accumulated * 100 / base) if base > 0 else 100


class Depreciation(db.Model):
    __tablename__ = "depreciations"
    __table_args__ = (db.UniqueConstraint("asset_id", "year", "month", name="uq_depreciation_period"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("assets.id", ondelete="CASCADE"), nullable=False, index=True)
    year = db.Column(db.SmallInteger, nullable=False)
    month = db.Column(db.SmallInteger, nullable=False)
    amount = db.Column(db.Numeric(18, 2), nullable=False)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


# ------------------------------------------------------------------ orçamento

class Budget(TimestampMixin, db.Model):
    __tablename__ = "budgets"
    __table_args__ = (db.UniqueConstraint("company_id", "year", "name", name="uq_budget"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    year = db.Column(db.SmallInteger, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    status = db.Column(db.String(10), default="draft", nullable=False)  # draft | approved
    notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_at = db.Column(db.DateTime)

    items = db.relationship("BudgetItem", backref="budget", cascade="all, delete-orphan", lazy="selectin")
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])


class BudgetItem(db.Model):
    __tablename__ = "budget_items"
    __table_args__ = (db.UniqueConstraint("budget_id", "account_id", "cost_center_id", name="uq_budget_item"),
                      db.CheckConstraint("amount >= 0", name="ck_budget_amount"))
    id = db.Column(db.Integer, primary_key=True)
    budget_id = db.Column(db.Integer, db.ForeignKey("budgets.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    cost_center_id = db.Column(db.Integer, db.ForeignKey("cost_centers.id", ondelete="RESTRICT"))
    amount = db.Column(db.Numeric(18, 2), nullable=False)  # valor anual
    notes = db.Column(db.String(300))

    account = db.relationship("Account")
    cost_center = db.relationship("CostCenter")
