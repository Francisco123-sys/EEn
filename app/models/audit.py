"""Audit trail (só de inserção), notificações e matriz de riscos."""
from sqlalchemy import event

from app.extensions import db
from app.models.core import TimestampMixin, utcnow


class ImmutableRecordError(Exception):
    pass


class AuditLog(db.Model):
    """Registo de actividades. Nunca é actualizado nem eliminado.

    A protecção é dupla: eventos do ORM (abaixo) e, em PostgreSQL, um trigger
    criado na migração inicial que rejeita UPDATE/DELETE ao nível da base de dados.
    """
    __tablename__ = "audit_logs"
    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="RESTRICT"), index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    user_email = db.Column(db.String(150))
    action = db.Column(db.String(60), nullable=False, index=True)
    entity = db.Column(db.String(60))
    entity_id = db.Column(db.String(40))
    old_values = db.Column(db.JSON)
    new_values = db.Column(db.JSON)
    result = db.Column(db.String(10), default="success", nullable=False)
    ip_address = db.Column(db.String(64))
    details = db.Column(db.String(500))

    user = db.relationship("User")


@event.listens_for(AuditLog, "before_update")
def _block_update(mapper, connection, target):
    raise ImmutableRecordError("Os registos de auditoria não podem ser alterados.")


@event.listens_for(AuditLog, "before_delete")
def _block_delete(mapper, connection, target):
    raise ImmutableRecordError("Os registos de auditoria não podem ser eliminados.")


class Notification(db.Model):
    __tablename__ = "notifications"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.String(500))
    link = db.Column(db.String(300))
    level = db.Column(db.String(10), default="info", nullable=False)
    is_read = db.Column(db.Boolean, default=False, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)


RISK_CATEGORIES = ["Financeiro", "Operacional", "Fiscal", "Conformidade", "Sistemas de informação", "Estratégico", "Reputacional"]
RISK_STATUSES = {"open": "Aberto", "mitigating": "Em mitigação", "monitoring": "Em monitorização", "closed": "Encerrado"}


def risk_band(score: int) -> tuple[str, str]:
    """Nível qualitativo a partir de probabilidade × impacto (1–25)."""
    if score >= 20:
        return "critical", "Crítico"
    if score >= 12:
        return "high", "Elevado"
    if score >= 6:
        return "moderate", "Moderado"
    return "low", "Baixo"


class Risk(TimestampMixin, db.Model):
    __tablename__ = "risks"
    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_risk_code"),
        db.CheckConstraint("probability BETWEEN 1 AND 5", name="ck_risk_probability"),
        db.CheckConstraint("impact BETWEEN 1 AND 5", name="ck_risk_impact"),
        db.CheckConstraint("residual_probability BETWEEN 1 AND 5", name="ck_risk_res_probability"),
        db.CheckConstraint("residual_impact BETWEEN 1 AND 5", name="ck_risk_res_impact"),
    )
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(20), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text)
    cause = db.Column(db.Text)
    consequence = db.Column(db.Text)
    probability = db.Column(db.SmallInteger, nullable=False)
    impact = db.Column(db.SmallInteger, nullable=False)
    existing_controls = db.Column(db.Text)
    residual_probability = db.Column(db.SmallInteger, nullable=False)
    residual_impact = db.Column(db.SmallInteger, nullable=False)
    owner = db.Column(db.String(150))
    mitigation_plan = db.Column(db.Text)
    due_date = db.Column(db.Date)
    status = db.Column(db.String(12), default="open", nullable=False)

    @property
    def inherent_score(self):
        return self.probability * self.impact

    @property
    def residual_score(self):
        return self.residual_probability * self.residual_impact

    @property
    def inherent_band(self):
        return risk_band(self.inherent_score)

    @property
    def residual_band(self):
        return risk_band(self.residual_score)

    @property
    def status_label(self):
        return RISK_STATUSES.get(self.status, self.status)
