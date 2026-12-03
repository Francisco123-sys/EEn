"""Regras do módulo de auditoria: papéis de trabalho, ciclo de vida das constatações e pareceres."""
from app.extensions import db
from app.models import AuditFinding, AuditReport, AuditWorkpaper, WorkpaperVersion, utcnow
from app.services.accounting import AccountingError
from app.services.audit_service import log_action

# ------------------------------------------------------------------ papéis de trabalho


def save_workpaper(wp: AuditWorkpaper, user, title, content, cross_refs, company_id):
    if wp.status == "approved":
        raise AccountingError("Papéis de trabalho aprovados não podem ser alterados.")
    if wp.id is not None and (wp.title != title or wp.content != content):
        db.session.add(WorkpaperVersion(workpaper_id=wp.id, version=wp.version, title=wp.title, content=wp.content,
                                        saved_by_id=user.id))
        wp.version += 1
    wp.title, wp.content, wp.cross_refs = title, content, cross_refs
    if wp.status == "in_review":
        wp.status = "draft"
    db.session.flush()
    log_action("workpaper.save", "audit_workpaper", wp.id, new={"ref": wp.reference, "version": wp.version},
               user=user, company_id=company_id)


def submit_workpaper(wp, user, company_id):
    if wp.status != "draft":
        raise AccountingError("O papel de trabalho não está em preparação.")
    wp.status = "in_review"
    log_action("workpaper.submit", "audit_workpaper", wp.id, user=user, company_id=company_id)


def review_workpaper(wp, user, approve, notes, company_id):
    if wp.status != "in_review":
        raise AccountingError("O papel de trabalho não foi submetido para revisão.")
    if wp.prepared_by_id == user.id:
        raise AccountingError("A revisão tem de ser feita por um supervisor diferente de quem preparou.")
    wp.reviewed_by_id, wp.reviewed_at, wp.review_notes = user.id, utcnow(), (notes or "").strip() or None
    wp.status = "approved" if approve else "draft"
    log_action("workpaper.review", "audit_workpaper", wp.id, new={"approved": approve}, details=notes, user=user,
               company_id=company_id)


# ------------------------------------------------------------------ constatações

# transições permitidas e quem as pode fazer
TRANSITIONS = {
    "identified": {"analysis": "audit.manage"},
    "analysis": {"confirmed": "audit.manage", "identified": "audit.manage"},
    "confirmed": {"implementing": "audit.respond"},
    "implementing": {"implemented": "audit.respond"},
    "implemented": {"verifying": "audit.manage", "implementing": "audit.manage"},
    "verifying": {"closed": "audit.opinion", "implementing": "audit.manage"},
    "closed": {},
}


def allowed_transitions(finding, user):
    return [s for s, perm in TRANSITIONS[finding.status].items() if user.can(perm)]


def transition_finding(finding: AuditFinding, user, new_status, notes, company_id):
    perm = TRANSITIONS.get(finding.status, {}).get(new_status)
    if perm is None:
        raise AccountingError("Mudança de estado não permitida.")
    if not user.can(perm):
        raise AccountingError("Não tem autorização para esta mudança de estado.")
    if new_status == "implementing" and not (finding.management_response and finding.corrective_action):
        raise AccountingError("Registe primeiro a resposta da gestão e a acção correctiva.")
    if new_status == "closed":
        if not notes or len(notes.strip()) < 10:
            raise AccountingError("O encerramento exige o registo da verificação da medida correctiva.")
        finding.verified_by_id, finding.verified_at = user.id, utcnow()
        finding.verification_notes = notes.strip()
    old = finding.status
    finding.status = new_status
    log_action("finding.status", "audit_finding", finding.id, old={"status": old}, new={"status": new_status},
               details=notes, user=user, company_id=company_id)


# ------------------------------------------------------------------ pareceres

OPINION_TEMPLATES = {
    "unmodified": (
        "Auditámos as demonstrações financeiras de {empresa}, que compreendem o balanço em {data_fim}, a demonstração "
        "dos resultados, a demonstração das alterações no capital próprio e a demonstração dos fluxos de caixa "
        "relativas ao período findo naquela data, e as notas anexas.\n\nEm nossa opinião, as demonstrações "
        "financeiras apresentam de forma verdadeira e apropriada, em todos os aspectos materiais, a posição "
        "financeira de {empresa} em {data_fim}, o seu desempenho financeiro e os seus fluxos de caixa, de acordo "
        "com o referencial contabilístico aplicável."),
    "qualified": (
        "Auditámos as demonstrações financeiras de {empresa} relativas ao período findo em {data_fim}.\n\n"
        "Em nossa opinião, excepto quanto aos efeitos da matéria descrita na secção «Bases para a opinião com "
        "reservas», as demonstrações financeiras apresentam de forma verdadeira e apropriada, em todos os aspectos "
        "materiais, a posição financeira de {empresa}.\n\nBases para a opinião com reservas: [descrever a matéria, "
        "o seu efeito e a razão da reserva]."),
    "adverse": (
        "Auditámos as demonstrações financeiras de {empresa} relativas ao período findo em {data_fim}.\n\n"
        "Em nossa opinião, devido à significância da matéria descrita na secção «Bases para a opinião adversa», as "
        "demonstrações financeiras não apresentam de forma verdadeira e apropriada a posição financeira de "
        "{empresa}.\n\nBases para a opinião adversa: [descrever]."),
    "disclaimer": (
        "Fomos contratados para auditar as demonstrações financeiras de {empresa} relativas ao período findo em "
        "{data_fim}.\n\nNão expressamos uma opinião sobre as demonstrações financeiras. Devido à significância da "
        "matéria descrita na secção «Bases para a escusa de opinião», não nos foi possível obter prova de auditoria "
        "suficiente e apropriada para proporcionar uma base para uma opinião.\n\nBases para a escusa de opinião: "
        "[descrever as limitações]."),
}


def opinion_template(kind, audit, company):
    return OPINION_TEMPLATES[kind].format(empresa=company.name, data_fim=audit.end_date.strftime("%d/%m/%Y"))


def approve_report(report: AuditReport, user, company_id):
    if not user.can("audit.opinion"):
        raise AccountingError("Só um auditor autorizado pode aprovar o relatório e o parecer.")
    if report.status != "review":
        raise AccountingError("Submeta o relatório para revisão antes de o aprovar.")
    if not report.opinion_type or not (report.opinion_text or "").strip():
        raise AccountingError("Seleccione e reveja o parecer antes de aprovar.")
    if report.prepared_by_id == user.id:
        raise AccountingError("A aprovação tem de ser feita por um auditor diferente de quem preparou o relatório.")
    report.status = "approved"
    report.approved_by_id, report.approved_at = user.id, utcnow()
    log_action("report.approve", "audit_report", report.id, new={"opinion": report.opinion_type}, user=user,
               company_id=company_id)
