"""Fase 5: auditorias, papéis de trabalho, constatações, relatórios, controlos internos e irregularidades."""
from app.extensions import db
from app.models.core import TimestampMixin, utcnow

AUDIT_TYPES = {"financial": "Financeira", "internal": "Interna", "external": "Externa", "operational": "Operacional",
               "tax": "Fiscal", "compliance": "Conformidade", "it": "Sistemas de informação"}
AUDIT_STATUSES = {"planned": "Planeada", "in_progress": "Em curso", "reporting": "Em relato", "closed": "Concluída"}
TASK_TYPES = {"control": "Teste de controlo", "substantive": "Teste substantivo", "analytical": "Procedimento analítico",
              "other": "Outro"}
TASK_STATUSES = {"pending": "Por iniciar", "in_progress": "Em curso", "done": "Concluído"}
WP_STATUSES = {"draft": "Em preparação", "in_review": "Em revisão", "approved": "Aprovado"}
RISK_LEVELS = {"low": "Baixo", "moderate": "Moderado", "high": "Elevado", "critical": "Crítico"}
FINDING_STATUSES = {"identified": "Identificada", "analysis": "Em análise", "confirmed": "Confirmada",
                    "implementing": "Em implementação", "implemented": "Implementada",
                    "verifying": "Em verificação", "closed": "Encerrada"}
OPINION_TYPES = {"unmodified": "Opinião não modificada", "qualified": "Opinião com reservas",
                 "adverse": "Opinião adversa", "disclaimer": "Escusa de opinião"}
REPORT_STATUSES = {"draft": "Minuta", "review": "Em revisão", "approved": "Aprovado pelo auditor"}


class Audit(TimestampMixin, db.Model):
    __tablename__ = "audits"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_audit_code"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(30), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    audit_type = db.Column(db.String(15), nullable=False)
    objectives = db.Column(db.Text)
    scope = db.Column(db.Text)
    criteria = db.Column(db.Text)
    department_id = db.Column(db.Integer, db.ForeignKey("departments.id", ondelete="SET NULL"))
    lead_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    team = db.Column(db.String(500))
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    methodology = db.Column(db.Text)
    resources = db.Column(db.Text)
    status = db.Column(db.String(12), default="planned", nullable=False)

    department = db.relationship("Department")
    lead = db.relationship("User")
    programs = db.relationship("AuditProgram", backref="audit", cascade="all, delete-orphan", lazy="selectin")
    workpapers = db.relationship("AuditWorkpaper", backref="audit", cascade="all, delete-orphan",
                                 order_by="AuditWorkpaper.reference")
    findings = db.relationship("AuditFinding", backref="audit", cascade="all, delete-orphan",
                               order_by="AuditFinding.code")

    @property
    def type_label(self):
        return AUDIT_TYPES.get(self.audit_type, self.audit_type)

    @property
    def status_label(self):
        return AUDIT_STATUSES.get(self.status, self.status)

    @property
    def progress(self):
        tasks = [t for p in self.programs for t in p.tasks]
        return int(sum(1 for t in tasks if t.status == "done") * 100 / len(tasks)) if tasks else 0


class AuditProgram(db.Model):
    __tablename__ = "audit_programs"
    id = db.Column(db.Integer, primary_key=True)
    audit_id = db.Column(db.Integer, db.ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    objective = db.Column(db.Text)
    tasks = db.relationship("AuditTask", backref="program", cascade="all, delete-orphan", lazy="selectin",
                            order_by="AuditTask.id")


class AuditTask(db.Model):
    __tablename__ = "audit_tasks"
    id = db.Column(db.Integer, primary_key=True)
    program_id = db.Column(db.Integer, db.ForeignKey("audit_programs.id", ondelete="CASCADE"), nullable=False,
                           index=True)
    procedure = db.Column(db.Text, nullable=False)
    task_type = db.Column(db.String(12), default="substantive", nullable=False)
    sample = db.Column(db.String(300))
    evidence_required = db.Column(db.String(300))
    responsible_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    due_date = db.Column(db.Date)
    status = db.Column(db.String(12), default="pending", nullable=False)
    result = db.Column(db.Text)

    responsible = db.relationship("User")

    @property
    def type_label(self):
        return TASK_TYPES.get(self.task_type, self.task_type)

    @property
    def status_label(self):
        return TASK_STATUSES.get(self.status, self.status)


class AuditWorkpaper(TimestampMixin, db.Model):
    __tablename__ = "audit_workpapers"
    __table_args__ = (db.UniqueConstraint("audit_id", "reference", name="uq_workpaper_ref"),)
    id = db.Column(db.Integer, primary_key=True)
    audit_id = db.Column(db.Integer, db.ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    reference = db.Column(db.String(20), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False)
    cross_refs = db.Column(db.String(300))
    version = db.Column(db.Integer, default=1, nullable=False)
    status = db.Column(db.String(10), default="draft", nullable=False)
    prepared_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    reviewed_at = db.Column(db.DateTime)
    review_notes = db.Column(db.Text)

    prepared_by = db.relationship("User", foreign_keys=[prepared_by_id])
    reviewed_by = db.relationship("User", foreign_keys=[reviewed_by_id])
    versions = db.relationship("WorkpaperVersion", backref="workpaper", cascade="all, delete-orphan",
                               order_by="WorkpaperVersion.version.desc()")

    @property
    def status_label(self):
        return WP_STATUSES.get(self.status, self.status)


class WorkpaperVersion(db.Model):
    __tablename__ = "workpaper_versions"
    id = db.Column(db.Integer, primary_key=True)
    workpaper_id = db.Column(db.Integer, db.ForeignKey("audit_workpapers.id", ondelete="CASCADE"), nullable=False,
                             index=True)
    version = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False)
    saved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    saved_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    saved_by = db.relationship("User")


class AuditFinding(TimestampMixin, db.Model):
    __tablename__ = "audit_findings"
    __table_args__ = (db.UniqueConstraint("audit_id", "code", name="uq_finding_code"),)
    id = db.Column(db.Integer, primary_key=True)
    audit_id = db.Column(db.Integer, db.ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(20), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    criteria = db.Column(db.Text)
    condition = db.Column(db.Text, nullable=False)
    cause = db.Column(db.Text)
    consequence = db.Column(db.Text)
    risk_level = db.Column(db.String(10), default="moderate", nullable=False)
    recommendation = db.Column(db.Text)
    management_response = db.Column(db.Text)
    corrective_action = db.Column(db.Text)
    responsible = db.Column(db.String(150))
    due_date = db.Column(db.Date)
    status = db.Column(db.String(12), default="identified", nullable=False)
    verified_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    verified_at = db.Column(db.DateTime)
    verification_notes = db.Column(db.Text)

    verified_by = db.relationship("User")
    evidence = db.relationship("AuditEvidence", backref="finding", cascade="all, delete-orphan")
    recommendations = db.relationship("AuditRecommendation", backref="finding", cascade="all, delete-orphan",
                                      order_by="AuditRecommendation.id")

    @property
    def status_label(self):
        return FINDING_STATUSES.get(self.status, self.status)

    @property
    def risk_label(self):
        return RISK_LEVELS.get(self.risk_level, self.risk_level)

    @property
    def is_overdue(self):
        from app.utils.dates import today
        return self.status not in ("implemented", "verifying", "closed") and self.due_date and self.due_date < today()


class AuditEvidence(db.Model):
    __tablename__ = "audit_evidence"
    id = db.Column(db.Integer, primary_key=True)
    audit_id = db.Column(db.Integer, db.ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, index=True)
    finding_id = db.Column(db.Integer, db.ForeignKey("audit_findings.id", ondelete="CASCADE"), index=True)
    workpaper_id = db.Column(db.Integer, db.ForeignKey("audit_workpapers.id", ondelete="SET NULL"))
    description = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(10), default="requested", nullable=False)  # requested | received
    document_id = db.Column(db.Integer, db.ForeignKey("documents.id", ondelete="SET NULL"))
    requested_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    document = db.relationship("Document")
    requested_by = db.relationship("User")


class AuditRecommendation(db.Model):
    """Acções de seguimento de uma constatação."""
    __tablename__ = "audit_recommendations"
    id = db.Column(db.Integer, primary_key=True)
    finding_id = db.Column(db.Integer, db.ForeignKey("audit_findings.id", ondelete="CASCADE"), nullable=False,
                           index=True)
    text = db.Column(db.Text, nullable=False)
    owner = db.Column(db.String(150))
    due_date = db.Column(db.Date)
    status = db.Column(db.String(12), default="pending", nullable=False)  # pending | in_progress | done
    completed_at = db.Column(db.Date)

    @property
    def is_overdue(self):
        from app.utils.dates import today
        return self.status != "done" and self.due_date and self.due_date < today()


class AuditReport(TimestampMixin, db.Model):
    __tablename__ = "audit_reports"
    id = db.Column(db.Integer, primary_key=True)
    audit_id = db.Column(db.Integer, db.ForeignKey("audits.id", ondelete="CASCADE"), nullable=False, unique=True)
    executive_summary = db.Column(db.Text)
    limitations = db.Column(db.Text)
    conclusions = db.Column(db.Text)
    opinion_type = db.Column(db.String(12))
    opinion_text = db.Column(db.Text)
    status = db.Column(db.String(10), default="draft", nullable=False)
    prepared_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    approved_by_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    approved_at = db.Column(db.DateTime)

    audit = db.relationship("Audit", backref=db.backref("report", uselist=False))
    prepared_by = db.relationship("User", foreign_keys=[prepared_by_id])
    approved_by = db.relationship("User", foreign_keys=[approved_by_id])

    @property
    def status_label(self):
        return REPORT_STATUSES.get(self.status, self.status)


CONTROL_TYPES = {"preventive": "Preventivo", "detective": "Detectivo", "corrective": "Correctivo"}
CONTROL_EFFECTIVENESS = {"untested": "Não testado", "effective": "Eficaz", "partial": "Parcialmente eficaz",
                         "ineffective": "Ineficaz"}


class InternalControl(TimestampMixin, db.Model):
    __tablename__ = "internal_controls"
    __table_args__ = (db.UniqueConstraint("company_id", "code", name="uq_control_code"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    risk_id = db.Column(db.Integer, db.ForeignKey("risks.id", ondelete="SET NULL"))
    control_type = db.Column(db.String(12), default="preventive", nullable=False)
    frequency = db.Column(db.String(50))
    owner = db.Column(db.String(150))
    last_test_date = db.Column(db.Date)
    effectiveness = db.Column(db.String(12), default="untested", nullable=False)

    risk = db.relationship("Risk", backref="controls")

    @property
    def type_label(self):
        return CONTROL_TYPES.get(self.control_type, self.control_type)

    @property
    def effectiveness_label(self):
        return CONTROL_EFFECTIVENESS.get(self.effectiveness, self.effectiveness)


IRREGULARITY_STATUSES = {"open": "Por analisar", "analysis": "Em análise", "confirmed": "Confirmada",
                         "dismissed": "Sem fundamento"}


class Irregularity(db.Model):
    """Indício detectado automaticamente. Exige análise humana; não é prova de fraude."""
    __tablename__ = "irregularities"
    __table_args__ = (db.UniqueConstraint("company_id", "fingerprint", name="uq_irregularity_fingerprint"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False, index=True)
    code = db.Column(db.String(20), nullable=False)
    rule = db.Column(db.String(10), nullable=False, index=True)
    fingerprint = db.Column(db.String(120), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    entity_type = db.Column(db.String(30))
    entity_id = db.Column(db.Integer)
    link = db.Column(db.String(300))
    evidence = db.Column(db.JSON)
    risk_level = db.Column(db.String(10), nullable=False)
    status = db.Column(db.String(10), default="open", nullable=False, index=True)
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    resolution_notes = db.Column(db.Text)
    detected_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    resolved_at = db.Column(db.DateTime)

    assigned_to = db.relationship("User")

    @property
    def status_label(self):
        return IRREGULARITY_STATUSES.get(self.status, self.status)

    @property
    def risk_label(self):
        return RISK_LEVELS.get(self.risk_level, self.risk_level)
