"""Despesas recorrentes, adiantamentos salariais, empréstimos e devoluções a fornecedores."""
from decimal import Decimal

from app.extensions import db
from app.models.core import TimestampMixin

ZERO = Decimal("0.00")


def _company_fk(ondelete="RESTRICT"):
    return db.Column(db.Integer, db.ForeignKey("companies.id", ondelete=ondelete), nullable=False, index=True)


class RecurringExpense(TimestampMixin, db.Model):
    """Modelo mensal: gera despesas em rascunho, que seguem a aprovação normal."""
    __tablename__ = "recurring_expenses"
    id = db.Column(db.Integer, primary_key=True)
    company_id = _company_fk("CASCADE")
    description = db.Column(db.String(250), nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id", ondelete="SET NULL"))
    expense_account_id = db.Column(db.Integer, db.ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    net = db.Column(db.Numeric(18, 2), nullable=False)
    tax_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    day_of_month = db.Column(db.SmallInteger, nullable=False)
    due_days = db.Column(db.SmallInteger, default=0, nullable=False)
    next_date = db.Column(db.Date, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    supplier = db.relationship("Supplier")
    expense_account = db.relationship("Account")
    created_by = db.relationship("User")


class SalaryAdvance(TimestampMixin, db.Model):
    __tablename__ = "salary_advances"
    __table_args__ = (db.CheckConstraint("amount > 0 AND installment > 0", name="ck_advance_amounts"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = _company_fk()
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id", ondelete="RESTRICT"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(18, 2), nullable=False)
    installment = db.Column(db.Numeric(18, 2), nullable=False)  # desconto por folha
    recovered = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    notes = db.Column(db.String(300))
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    employee = db.relationship("Employee")
    entry = db.relationship("JournalEntry")

    @property
    def outstanding(self):
        return self.amount - self.recovered


class Loan(TimestampMixin, db.Model):
    __tablename__ = "loans"
    __table_args__ = (db.CheckConstraint("principal > 0 AND months > 0 AND annual_rate >= 0", name="ck_loan"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = _company_fk()
    lender = db.Column(db.String(200), nullable=False)
    reference = db.Column(db.String(100))
    date = db.Column(db.Date, nullable=False)
    principal = db.Column(db.Numeric(18, 2), nullable=False)
    annual_rate = db.Column(db.Numeric(7, 4), nullable=False)
    months = db.Column(db.SmallInteger, nullable=False)
    bank_account_id = db.Column(db.Integer, db.ForeignKey("bank_accounts.id", ondelete="RESTRICT"), nullable=False)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    bank_account = db.relationship("BankAccount")
    entry = db.relationship("JournalEntry")
    installments = db.relationship("LoanInstallment", backref="loan", cascade="all, delete-orphan",
                                   order_by="LoanInstallment.number", lazy="selectin")

    @property
    def outstanding(self):
        return sum((i.principal for i in self.installments if i.paid_date is None), ZERO)

    @property
    def next_installment(self):
        return next((i for i in self.installments if i.paid_date is None), None)


class LoanInstallment(db.Model):
    __tablename__ = "loan_installments"
    __table_args__ = (db.UniqueConstraint("loan_id", "number", name="uq_loan_installment"),)
    id = db.Column(db.Integer, primary_key=True)
    loan_id = db.Column(db.Integer, db.ForeignKey("loans.id", ondelete="CASCADE"), nullable=False, index=True)
    number = db.Column(db.SmallInteger, nullable=False)
    due_date = db.Column(db.Date, nullable=False)
    principal = db.Column(db.Numeric(18, 2), nullable=False)
    interest = db.Column(db.Numeric(18, 2), nullable=False)
    paid_date = db.Column(db.Date)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))

    entry = db.relationship("JournalEntry")

    @property
    def total(self):
        return self.principal + self.interest


class SupplierReturn(TimestampMixin, db.Model):
    __tablename__ = "supplier_returns"
    id = db.Column(db.Integer, primary_key=True)
    company_id = _company_fk()
    expense_id = db.Column(db.Integer, db.ForeignKey("expenses.id", ondelete="RESTRICT"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(300), nullable=False)
    net = db.Column(db.Numeric(18, 2), nullable=False)
    tax_amount = db.Column(db.Numeric(18, 2), default=ZERO, nullable=False)
    total = db.Column(db.Numeric(18, 2), nullable=False)
    entry_id = db.Column(db.Integer, db.ForeignKey("journal_entries.id"))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    lines = db.Column(db.JSON, nullable=False)  # [{product_id, quantity, net}]

    expense = db.relationship("Expense", backref="returns")
    entry = db.relationship("JournalEntry")
