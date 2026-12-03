"""Empresas, utilizadores, funções e permissões, estrutura organizacional."""
from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TimestampMixin:
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


user_roles = db.Table(
    "user_roles",
    db.Column("user_id", db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    db.Column("role_id", db.Integer, db.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
)

role_permissions = db.Table(
    "role_permissions",
    db.Column("role_id", db.Integer, db.ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    db.Column("permission_id", db.Integer, db.ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)


class Company(TimestampMixin, db.Model):
    __tablename__ = "companies"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    nuit = db.Column(db.String(20), unique=True, nullable=False, index=True)
    trade_name = db.Column(db.String(200))
    province = db.Column(db.String(40))
    city = db.Column(db.String(100))
    activity = db.Column(db.String(200))
    address = db.Column(db.String(300))
    phone = db.Column(db.String(50))
    email = db.Column(db.String(120))
    legal_representative = db.Column(db.String(150))
    share_capital = db.Column(db.Numeric(18, 2), default=0)
    currency = db.Column(db.String(3), default="MZN", nullable=False)
    fiscal_year_start_month = db.Column(db.SmallInteger, default=1, nullable=False)
    tax_regime = db.Column(db.String(80))
    bank_details = db.Column(db.Text)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    is_demo = db.Column(db.Boolean, default=False, nullable=False)
    logo_document_id = db.Column(db.Integer, db.ForeignKey("documents.id", ondelete="SET NULL", use_alter=True,
                                                           name="fk_company_logo"))

    departments = db.relationship("Department", backref="company", lazy="dynamic", cascade="all, delete-orphan")
    cost_centers = db.relationship("CostCenter", backref="company", lazy="dynamic", cascade="all, delete-orphan")


class Permission(db.Model):
    __tablename__ = "permissions"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(80), unique=True, nullable=False)
    description = db.Column(db.String(200), nullable=False)
    module = db.Column(db.String(50), nullable=False)


class Role(db.Model):
    __tablename__ = "roles"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(50), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(300))
    is_system = db.Column(db.Boolean, default=False, nullable=False)
    permissions = db.relationship("Permission", secondary=role_permissions, lazy="selectin")


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    # NULL apenas para o Super Administrador (acesso a todas as empresas)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), index=True)
    name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    is_active_flag = db.Column("is_active", db.Boolean, default=True, nullable=False)
    totp_secret = db.Column(db.String(64))
    totp_enabled = db.Column(db.Boolean, default=False, nullable=False)
    last_login_at = db.Column(db.DateTime)

    company = db.relationship("Company")
    roles = db.relationship("Role", secondary=user_roles, lazy="selectin")

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_active(self):
        return self.is_active_flag

    @property
    def is_superadmin(self) -> bool:
        return any(r.code == "superadmin" for r in self.roles)

    @property
    def permission_codes(self) -> set[str]:
        codes = set()
        for role in self.roles:
            codes.update(p.code for p in role.permissions)
        return codes

    def can(self, permission: str) -> bool:
        return self.is_superadmin or permission in self.permission_codes

    @property
    def role_names(self) -> str:
        return ", ".join(r.name for r in self.roles) or "Sem função"

    @property
    def initials(self) -> str:
        parts = [p for p in self.name.split() if p]
        return "".join(p[0] for p in parts[:2]).upper() or "?"


class LoginAttempt(db.Model):
    __tablename__ = "login_attempts"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(150), nullable=False, index=True)
    ip_address = db.Column(db.String(64), index=True)
    success = db.Column(db.Boolean, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)


class Department(TimestampMixin, db.Model):
    __tablename__ = "departments"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_department_code"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)


class Branch(TimestampMixin, db.Model):
    __tablename__ = "branches"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_branch_code"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    address = db.Column(db.String(300))
    is_active = db.Column(db.Boolean, default=True, nullable=False)


class CostCenter(TimestampMixin, db.Model):
    __tablename__ = "cost_centers"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_cost_center_code"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id", ondelete="SET NULL"))
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    department = db.relationship("Department")


class SystemSetting(db.Model):
    __tablename__ = "system_settings"
    __table_args__ = (db.UniqueConstraint("company_id", "key", name="uq_setting_key"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"))
    key = db.Column(db.String(100), nullable=False)
    value = db.Column(db.Text)
