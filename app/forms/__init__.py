from flask_wtf import FlaskForm
from wtforms import (BooleanField, DateField, DecimalField, EmailField, IntegerField, PasswordField, SelectField,
                     SelectMultipleField, StringField, TextAreaField)
from wtforms.validators import Email, InputRequired, Length, NumberRange, Optional, Regexp, ValidationError

from app.models import (ACCOUNT_CATEGORIES, ACCOUNT_TYPES, ASSET_CATEGORIES, ASSET_STATUSES, AUDIT_STATUSES,
                        AUDIT_TYPES, BANK_KINDS, CONTRACT_TYPES, CONTROL_EFFECTIVENESS, CONTROL_TYPES,
                        DEPRECIATION_METHODS, DOCUMENT_CATEGORIES, PAYMENT_METHODS, RISK_CATEGORIES, RISK_LEVELS,
                        RISK_STATUSES, TASK_STATUSES, TASK_TYPES, TAX_KINDS)
from app.utils.money import to_decimal

NUIT = Regexp(r"^\d{9}$", message="O NUIT tem 9 algarismos.")


class LoginForm(FlaskForm):
    # Sem Email(): o email_validator rejeita domínios reservados (.local/.test) usados em contas internas
    # e de demonstração; no login basta comparar com as contas existentes.
    email = EmailField("Email", validators=[InputRequired(), Length(max=150),
                                            Regexp(r"^[^@\s]+@[^@\s]+$", message="Email inválido.")])
    password = PasswordField("Palavra-passe", validators=[InputRequired(), Length(max=200)])
    remember = BooleanField("Manter sessão neste dispositivo")


class TotpForm(FlaskForm):
    code = StringField("Código de 6 dígitos", validators=[InputRequired(), Regexp(r"^\s*\d{3}\s?\d{3}\s*$")])


class ChangePasswordForm(FlaskForm):
    current = PasswordField("Palavra-passe actual", validators=[InputRequired()])
    new = PasswordField("Nova palavra-passe", validators=[InputRequired(), Length(min=10, max=200)])
    confirm = PasswordField("Confirmar", validators=[InputRequired()])

    def validate_confirm(self, field):
        if field.data != self.new.data:
            raise ValidationError("As palavras-passe não coincidem.")


class MoneyField(StringField):
    """Campo monetário: aceita «1 234,56» ou «1234.56» e devolve Decimal (nunca float)."""

    def process_formdata(self, valuelist):
        raw = valuelist[0].strip() if valuelist and valuelist[0] else ""
        if not raw:
            self.data = None
            return
        try:
            self.data = to_decimal(raw)
        except ValueError:
            self.data = None
            raise ValueError("Valor monetário inválido.")

    def _value(self):
        if self.raw_data:
            return self.raw_data[0]
        return "" if self.data is None else f"{self.data:.2f}".replace(".", ",")

    @property
    def decimal(self):
        return self.data


class CompanyForm(FlaskForm):
    name = StringField("Nome / firma", validators=[InputRequired(), Length(max=200)])
    trade_name = StringField("Nome comercial", validators=[Optional(), Length(max=200)])
    nuit = StringField("NUIT", validators=[InputRequired(), NUIT])
    province = SelectField("Província", choices=[("", "—")] + [(p, p) for p in (
        "Cabo Delgado", "Gaza", "Inhambane", "Manica", "Maputo Cidade", "Maputo Província", "Nampula", "Niassa",
        "Sofala", "Tete", "Zambézia")], validators=[Optional()])
    city = StringField("Cidade", validators=[Optional(), Length(max=100)])
    activity = StringField("Actividade económica", validators=[Optional(), Length(max=200)])
    address = StringField("Endereço", validators=[Optional(), Length(max=300)])
    phone = StringField("Telefone", validators=[Optional(), Length(max=50)])
    email = EmailField("Email", validators=[Optional(), Email(), Length(max=120)])
    legal_representative = StringField("Representante legal", validators=[Optional(), Length(max=150)])
    share_capital = MoneyField("Capital social", validators=[Optional()])
    currency = SelectField("Moeda principal", choices=[("MZN", "Metical (MZN)"), ("USD", "Dólar (USD)"),
                                                       ("EUR", "Euro (EUR)"), ("ZAR", "Rand (ZAR)")])
    fiscal_year_start_month = SelectField("Início do exercício", coerce=int, choices=[
        (i, m) for i, m in enumerate(["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho",
                                      "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"], start=1)])
    tax_regime = StringField("Regime fiscal", validators=[Optional(), Length(max=80)])
    bank_details = TextAreaField("Dados bancários", validators=[Optional(), Length(max=1000)])
    install_chart = BooleanField("Instalar o plano de contas base (PGC-NIRF, a validar)", default=True)


class UserForm(FlaskForm):
    name = StringField("Nome completo", validators=[InputRequired(), Length(max=150)])
    email = EmailField("Email", validators=[InputRequired(), Email(), Length(max=150)])
    company_id = SelectField("Empresa", coerce=int)
    roles = SelectMultipleField("Perfis", coerce=int, validators=[InputRequired(message="Seleccione um perfil.")])
    password = PasswordField("Palavra-passe", validators=[Optional(), Length(min=10, max=200)])
    is_active = BooleanField("Activo", default=True)


class AccountForm(FlaskForm):
    code = StringField("Código", validators=[InputRequired(), Length(max=20),
                                             Regexp(r"^\d+(\.\d+)*$", message="Use algarismos e pontos (ex.: 62.1).")])
    name = StringField("Designação", validators=[InputRequired(), Length(max=200)])
    type = SelectField("Natureza", choices=list(ACCOUNT_TYPES.items()))
    category = SelectField("Classificação funcional", choices=list(ACCOUNT_CATEGORIES.items()))
    parent_id = SelectField("Conta-mãe", coerce=int)
    allows_posting = BooleanField("Conta de movimento (recebe lançamentos)", default=True)
    is_active = BooleanField("Activa", default=True)


class RiskForm(FlaskForm):
    code = StringField("Código", validators=[InputRequired(), Length(max=20)])
    title = StringField("Risco", validators=[InputRequired(), Length(max=200)])
    category = SelectField("Categoria", choices=[(c, c) for c in RISK_CATEGORIES])
    description = TextAreaField("Descrição", validators=[Optional(), Length(max=3000)])
    cause = TextAreaField("Causa", validators=[Optional(), Length(max=3000)])
    consequence = TextAreaField("Consequência", validators=[Optional(), Length(max=3000)])
    probability = IntegerField("Probabilidade (1–5)", validators=[InputRequired(), NumberRange(1, 5)])
    impact = IntegerField("Impacto (1–5)", validators=[InputRequired(), NumberRange(1, 5)])
    existing_controls = TextAreaField("Controlos existentes", validators=[Optional(), Length(max=3000)])
    residual_probability = IntegerField("Probabilidade residual", validators=[InputRequired(), NumberRange(1, 5)])
    residual_impact = IntegerField("Impacto residual", validators=[InputRequired(), NumberRange(1, 5)])
    owner = StringField("Responsável", validators=[Optional(), Length(max=150)])
    mitigation_plan = TextAreaField("Plano de mitigação", validators=[Optional(), Length(max=3000)])
    due_date = DateField("Prazo", validators=[Optional()])
    status = SelectField("Estado", choices=list(RISK_STATUSES.items()))


# ================================================================ fase 3–5

OPT_NUIT = Regexp(r"^(\d{9})?$", message="O NUIT tem 9 algarismos.")


def _opt_int(value):
    try:
        return int(value) if value not in (None, "", "0", "None") else None
    except (TypeError, ValueError):
        return None


class PartnerForm(FlaskForm):
    code = StringField("Código", validators=[Optional(), Length(max=20)], description="Gerado automaticamente se vazio")
    name = StringField("Nome / firma", validators=[InputRequired(), Length(max=200)])
    nuit = StringField("NUIT", validators=[Optional(), OPT_NUIT])
    phone = StringField("Telefone", validators=[Optional(), Length(max=50)])
    email = EmailField("Email", validators=[Optional(), Email(), Length(max=150)])
    address = StringField("Endereço", validators=[Optional(), Length(max=300)])
    bank_details = StringField("Dados bancários (NIB)", validators=[Optional(), Length(max=300)])
    payment_terms_days = IntegerField("Prazo de pagamento (dias)", default=30, validators=[NumberRange(0, 365)])
    notes = TextAreaField("Observações", validators=[Optional(), Length(max=2000)])
    is_active = BooleanField("Activo", default=True)


class ClientForm(PartnerForm):
    credit_limit = MoneyField("Limite de crédito", validators=[Optional()], description="0 = sem limite")


class SupplierForm(PartnerForm):
    pass


class ProductForm(FlaskForm):
    sku = StringField("Código SKU", validators=[InputRequired(), Length(max=40)])
    barcode = StringField("Código de barras", validators=[Optional(), Length(max=60)])
    name = StringField("Nome do produto", validators=[InputRequired(), Length(max=200)])
    category = StringField("Categoria", validators=[Optional(), Length(max=80)])
    unit = StringField("Unidade", default="un", validators=[InputRequired(), Length(max=12)])
    supplier_id = SelectField("Fornecedor habitual", coerce=_opt_int, validators=[Optional()])
    tax_id = SelectField("IVA nas vendas", coerce=_opt_int, validators=[Optional()])
    purchase_price = MoneyField("Preço de compra (referência)", validators=[Optional()])
    sale_price = MoneyField("Preço de venda (sem IVA)", validators=[Optional()])
    min_stock = DecimalField("Stock mínimo", places=3, default=0, validators=[Optional(), NumberRange(0)])
    is_active = BooleanField("Activo", default=True)


class ExpenseForm(FlaskForm):
    supplier_id = SelectField("Fornecedor", coerce=_opt_int, validators=[Optional()])
    supplier_doc = StringField("N.º do documento do fornecedor", validators=[Optional(), Length(max=60)])
    date = DateField("Data", validators=[InputRequired()])
    due_date = DateField("Vencimento", validators=[InputRequired()])
    description = StringField("Descrição", validators=[InputRequired(), Length(max=300)])
    expense_account_id = SelectField("Conta de gastos / activo", coerce=int)
    cost_center_id = SelectField("Centro de custos", coerce=_opt_int, validators=[Optional()])
    net = MoneyField("Valor líquido", validators=[InputRequired()])
    tax_amount = MoneyField("IVA", validators=[Optional()])


class RevenueForm(FlaskForm):
    date = DateField("Data", validators=[InputRequired()])
    client_id = SelectField("Cliente (opcional)", coerce=_opt_int, validators=[Optional()])
    description = StringField("Descrição", validators=[InputRequired(), Length(max=300)])
    revenue_account_id = SelectField("Conta de rendimentos", coerce=int)
    bank_account_id = SelectField("Recebido em", coerce=int)
    cost_center_id = SelectField("Centro de custos", coerce=_opt_int, validators=[Optional()])
    method = SelectField("Meio de recebimento", choices=list(PAYMENT_METHODS.items()))
    net = MoneyField("Valor líquido", validators=[InputRequired()])
    tax_amount = MoneyField("IVA", validators=[Optional()])
    reference = StringField("Referência", validators=[Optional(), Length(max=100)])


class BankAccountForm(FlaskForm):
    name = StringField("Designação", validators=[InputRequired(), Length(max=150)])
    kind = SelectField("Tipo", choices=list(BANK_KINDS.items()))
    bank_name = StringField("Banco / operador", validators=[Optional(), Length(max=150)])
    number = StringField("NIB / IBAN / n.º", validators=[Optional(), Length(max=60)])
    currency = SelectField("Moeda", choices=[(c, c) for c in ("MZN", "USD", "EUR", "ZAR")])
    account_id = SelectField("Conta contabilística", coerce=int)
    is_active = BooleanField("Activa", default=True)


class TaxForm(FlaskForm):
    code = StringField("Código", validators=[InputRequired(), Length(max=20)])
    name = StringField("Designação", validators=[InputRequired(), Length(max=150)])
    kind = SelectField("Tipo", choices=list(TAX_KINDS.items()))
    rate = DecimalField("Taxa (%)", places=4, validators=[Optional(), NumberRange(0, 100)])
    brackets = TextAreaField("Escalões progressivos (IRPS)", validators=[Optional(), Length(max=2000)],
                             description="Uma linha por escalão: limite superior;taxa. Último escalão: -;taxa")
    valid_from = DateField("Em vigor desde", validators=[InputRequired()])
    valid_to = DateField("Em vigor até", validators=[Optional()])
    due_day = IntegerField("Dia de pagamento (mês seguinte)", validators=[Optional(), NumberRange(1, 31)])
    account_id = SelectField("Conta contabilística (imposto a pagar)", coerce=_opt_int, validators=[Optional()])
    legal_reference = StringField("Referência legal", validators=[Optional(), Length(max=300)])
    is_validated = BooleanField("Validado por profissional qualificado")
    validated_by = StringField("Validado por", validators=[Optional(), Length(max=150)])
    notes = TextAreaField("Notas", validators=[Optional(), Length(max=2000)])
    is_active = BooleanField("Activo", default=True)


class ObligationForm(FlaskForm):
    tax_id = SelectField("Imposto", coerce=int)
    description = StringField("Descrição", validators=[InputRequired(), Length(max=300)])
    period_year = IntegerField("Ano", validators=[InputRequired(), NumberRange(2000, 2100)])
    period_month = IntegerField("Mês (opcional)", validators=[Optional(), NumberRange(1, 12)])
    due_date = DateField("Vencimento", validators=[InputRequired()])
    amount = MoneyField("Valor", validators=[InputRequired()])


class EmployeeForm(FlaskForm):
    code = StringField("N.º mecanográfico", validators=[InputRequired(), Length(max=20)])
    name = StringField("Nome completo", validators=[InputRequired(), Length(max=150)])
    nuit = StringField("NUIT", validators=[Optional(), OPT_NUIT])
    inss_number = StringField("N.º de beneficiário INSS", validators=[Optional(), Length(max=30)])
    department_id = SelectField("Departamento", coerce=_opt_int, validators=[Optional()])
    cost_center_id = SelectField("Centro de custos", coerce=_opt_int, validators=[Optional()])
    position = StringField("Cargo", validators=[InputRequired(), Length(max=120)])
    contract_type = SelectField("Contrato", choices=list(CONTRACT_TYPES.items()))
    hire_date = DateField("Data de admissão", validators=[InputRequired()])
    end_date = DateField("Fim do contrato", validators=[Optional()])
    base_salary = MoneyField("Salário base", validators=[InputRequired()])
    allowances = MoneyField("Subsídios fixos", validators=[Optional()])
    dependents = IntegerField("Dependentes", default=0, validators=[NumberRange(0, 20)])
    bank_details = StringField("Conta bancária", validators=[Optional(), Length(max=200)])
    email = EmailField("Email", validators=[Optional(), Email(), Length(max=150)])
    phone = StringField("Telefone", validators=[Optional(), Length(max=50)])
    is_active = BooleanField("Activo", default=True)


class AssetForm(FlaskForm):
    code = StringField("Código patrimonial", validators=[InputRequired(), Length(max=30)])
    name = StringField("Designação", validators=[InputRequired(), Length(max=200)])
    category = SelectField("Categoria", choices=[(c, c) for c in ASSET_CATEGORIES])
    acquisition_date = DateField("Data de aquisição", validators=[InputRequired()])
    acquisition_value = MoneyField("Valor de aquisição", validators=[InputRequired()])
    useful_life_months = IntegerField("Vida útil (meses)", validators=[InputRequired(), NumberRange(1, 1200)])
    method = SelectField("Método de depreciação", choices=list(DEPRECIATION_METHODS.items()))
    residual_value = MoneyField("Valor residual", validators=[Optional()])
    location = StringField("Localização", validators=[Optional(), Length(max=150)])
    responsible = StringField("Responsável", validators=[Optional(), Length(max=150)])
    status = SelectField("Estado", choices=list(ASSET_STATUSES.items()))
    supplier_id = SelectField("Fornecedor", coerce=_opt_int, validators=[Optional()])
    cost_center_id = SelectField("Centro de custos", coerce=_opt_int, validators=[Optional()])
    notes = TextAreaField("Observações", validators=[Optional(), Length(max=2000)])


class BudgetForm(FlaskForm):
    year = IntegerField("Ano", validators=[InputRequired(), NumberRange(2000, 2100)])
    name = StringField("Designação", validators=[InputRequired(), Length(max=150)])
    notes = TextAreaField("Notas", validators=[Optional(), Length(max=2000)])


class AuditForm(FlaskForm):
    code = StringField("Código", validators=[InputRequired(), Length(max=30)])
    title = StringField("Título", validators=[InputRequired(), Length(max=200)])
    audit_type = SelectField("Tipo", choices=list(AUDIT_TYPES.items()))
    lead_id = SelectField("Auditor responsável", coerce=int)
    department_id = SelectField("Departamento auditado", coerce=_opt_int, validators=[Optional()])
    team = StringField("Equipa de auditoria", validators=[Optional(), Length(max=500)])
    start_date = DateField("Início", validators=[InputRequired()])
    end_date = DateField("Conclusão prevista", validators=[InputRequired()])
    status = SelectField("Estado", choices=list(AUDIT_STATUSES.items()))
    objectives = TextAreaField("Objectivos", validators=[Optional(), Length(max=5000)])
    scope = TextAreaField("Âmbito", validators=[Optional(), Length(max=5000)])
    criteria = TextAreaField("Critérios", validators=[Optional(), Length(max=5000)])
    methodology = TextAreaField("Metodologia", validators=[Optional(), Length(max=5000)])
    resources = TextAreaField("Recursos", validators=[Optional(), Length(max=3000)])

    def validate_end_date(self, field):
        if self.start_date.data and field.data and field.data < self.start_date.data:
            raise ValidationError("A conclusão não pode ser anterior ao início.")


class ProgramForm(FlaskForm):
    title = StringField("Programa / área", validators=[InputRequired(), Length(max=200)])
    objective = TextAreaField("Objectivo", validators=[Optional(), Length(max=3000)])


class TaskForm(FlaskForm):
    procedure = TextAreaField("Procedimento / actividade", validators=[InputRequired(), Length(max=3000)])
    task_type = SelectField("Tipo de teste", choices=list(TASK_TYPES.items()))
    sample = StringField("Amostra", validators=[Optional(), Length(max=300)])
    evidence_required = StringField("Evidências necessárias", validators=[Optional(), Length(max=300)])
    responsible_id = SelectField("Responsável", coerce=_opt_int, validators=[Optional()])
    due_date = DateField("Prazo", validators=[Optional()])
    status = SelectField("Estado", choices=list(TASK_STATUSES.items()))
    result = TextAreaField("Resultado", validators=[Optional(), Length(max=5000)])


class WorkpaperForm(FlaskForm):
    reference = StringField("Referência", validators=[InputRequired(), Length(max=20)], description="Ex.: A.1, B.2")
    title = StringField("Título", validators=[InputRequired(), Length(max=200)])
    content = TextAreaField("Conteúdo / observações", validators=[InputRequired(), Length(max=50000)])
    cross_refs = StringField("Referências cruzadas", validators=[Optional(), Length(max=300)])


class FindingForm(FlaskForm):
    code = StringField("Código", validators=[InputRequired(), Length(max=20)])
    title = StringField("Título", validators=[InputRequired(), Length(max=200)])
    criteria = TextAreaField("Critério", validators=[Optional(), Length(max=5000)])
    condition = TextAreaField("Condição encontrada", validators=[InputRequired(), Length(max=5000)])
    cause = TextAreaField("Causa", validators=[Optional(), Length(max=5000)])
    consequence = TextAreaField("Consequência", validators=[Optional(), Length(max=5000)])
    risk_level = SelectField("Nível de risco", choices=list(RISK_LEVELS.items()))
    recommendation = TextAreaField("Recomendação", validators=[Optional(), Length(max=5000)])
    responsible = StringField("Responsável pela implementação", validators=[Optional(), Length(max=150)])
    due_date = DateField("Prazo de implementação", validators=[Optional()])


class ResponseForm(FlaskForm):
    management_response = TextAreaField("Resposta da gestão", validators=[InputRequired(), Length(max=5000)])
    corrective_action = TextAreaField("Acção correctiva", validators=[InputRequired(), Length(max=5000)])
    responsible = StringField("Responsável", validators=[Optional(), Length(max=150)])
    due_date = DateField("Prazo", validators=[Optional()])


class ReportForm(FlaskForm):
    executive_summary = TextAreaField("Sumário executivo", validators=[Optional(), Length(max=20000)])
    limitations = TextAreaField("Limitações", validators=[Optional(), Length(max=10000)])
    conclusions = TextAreaField("Conclusões", validators=[Optional(), Length(max=20000)])
    opinion_type = SelectField("Modelo de parecer", choices=[("", "— Seleccionar —"), ("unmodified", "Opinião não modificada"),
                                                             ("qualified", "Opinião com reservas"),
                                                             ("adverse", "Opinião adversa"),
                                                             ("disclaimer", "Escusa de opinião")],
                               validators=[Optional()])
    opinion_text = TextAreaField("Texto do parecer (rever e adaptar)", validators=[Optional(), Length(max=20000)])


class ControlForm(FlaskForm):
    code = StringField("Código", validators=[InputRequired(), Length(max=20)])
    name = StringField("Controlo", validators=[InputRequired(), Length(max=200)])
    description = TextAreaField("Descrição", validators=[Optional(), Length(max=3000)])
    risk_id = SelectField("Risco mitigado", coerce=_opt_int, validators=[Optional()])
    control_type = SelectField("Tipo", choices=list(CONTROL_TYPES.items()))
    frequency = StringField("Frequência", validators=[Optional(), Length(max=50)])
    owner = StringField("Responsável", validators=[Optional(), Length(max=150)])
    last_test_date = DateField("Último teste", validators=[Optional()])
    effectiveness = SelectField("Eficácia", choices=list(CONTROL_EFFECTIVENESS.items()))


class DepartmentForm(FlaskForm):
    code = StringField("Código", validators=[InputRequired(), Length(max=20)])
    name = StringField("Designação", validators=[InputRequired(), Length(max=150)])
    is_active = BooleanField("Activo", default=True)


class CostCenterForm(DepartmentForm):
    department_id = SelectField("Departamento", coerce=_opt_int, validators=[Optional()])


class BranchForm(DepartmentForm):
    address = StringField("Endereço", validators=[Optional(), Length(max=300)])


class DocumentForm(FlaskForm):
    title = StringField("Título", validators=[Optional(), Length(max=200)])
    category = SelectField("Categoria", choices=[(c, c) for c in DOCUMENT_CATEGORIES])
    description = StringField("Descrição", validators=[Optional(), Length(max=500)])
