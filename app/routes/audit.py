"""Fase 5: auditorias, programas, papéis de trabalho, constatações, relatórios, controlos e irregularidades."""
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.forms import (AuditForm, ControlForm, FindingForm, ProgramForm, ReportForm, ResponseForm, TaskForm,
                       WorkpaperForm)
from app.models import (AUDIT_STATUSES, AUDIT_TYPES, FINDING_STATUSES, IRREGULARITY_STATUSES, OPINION_TYPES,
                        RISK_LEVELS, Audit, AuditEvidence, AuditFinding, AuditProgram, AuditRecommendation,
                        AuditReport, AuditTask, AuditWorkpaper, Document, InternalControl, Irregularity, utcnow)
from app.services import audit_work as svc
from app.services.accounting import AccountingError
from app.services.alerts import run_all_checks
from app.services.audit_service import log_action, snapshot
from app.services.documents import attachments
from app.utils import choices
from app.utils.crud import Crud, register
from app.utils.dates import parse_date, today
from app.utils.export import table_response
from app.utils.pdf import audit_report_pdf
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("audit", __name__, url_prefix="/auditoria")

AUDIT_FIELDS = ("code", "title", "audit_type", "lead_id", "department_id", "team", "start_date", "end_date", "status")
FINDING_FIELDS = ("code", "title", "risk_level", "status", "responsible", "due_date")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def _audit_of(obj):
    audit = obj if isinstance(obj, Audit) else obj.audit
    if audit.company_id != g.company.id:
        abort(404)
    return audit


def _get(model, obj_id):
    obj = db.session.get(model, obj_id)
    if obj is None:
        abort(404)
    if isinstance(obj, AuditTask):
        _audit_of(obj.program)
    else:
        _audit_of(obj)
    return obj


def _commit(msg, endpoint, **kw):
    db.session.commit()
    flash(msg, "success")
    return redirect(url_for(endpoint, **kw))


# ================================================================ auditorias

@bp.get("/")
@permission_required("audit.view")
def index():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    query = scoped(Audit)
    if q:
        query = query.filter(or_(Audit.code.ilike(f"%{q}%"), Audit.title.ilike(f"%{q}%")))
    if status in AUDIT_STATUSES:
        query = query.filter(Audit.status == status)
    audits = query.order_by(Audit.start_date.desc()).all()
    findings = AuditFinding.query.join(Audit).filter(Audit.company_id == g.company.id).all()
    stats = {"open_findings": sum(1 for f in findings if f.status != "closed"),
             "overdue": sum(1 for f in findings if f.is_overdue),
             "critical": sum(1 for f in findings if f.risk_level == "critical" and f.status != "closed"),
             "irregularities": scoped(Irregularity).filter(Irregularity.status.in_(("open", "analysis"))).count()}
    return render_template("audit/index.html", audits=audits, q=q, status=status, statuses=AUDIT_STATUSES,
                           stats=stats, findings=findings)


@bp.route("/nova", methods=["GET", "POST"])
@bp.route("/<int:audit_id>/editar", methods=["GET", "POST"])
@permission_required("audit.manage")
def audit_form(audit_id=None):
    audit = get_scoped_or_404(Audit, audit_id) if audit_id else None
    form = AuditForm(obj=audit)
    form.lead_id.choices = choices.company_users(permission="audit.manage")
    form.department_id.choices = choices.departments()
    if request.method == "GET" and audit is None:
        form.code.data = f"AUD-{today().year}-{scoped(Audit).count() + 1:03d}"
        form.lead_id.data = current_user.id
    if form.validate_on_submit():
        clash = scoped(Audit).filter(Audit.code == form.code.data.strip())
        if audit:
            clash = clash.filter(Audit.id != audit.id)
        if clash.first():
            flash("Já existe uma auditoria com este código.", "danger")
        else:
            old = snapshot(audit, AUDIT_FIELDS) if audit else None
            if audit is None:
                audit = Audit(company_id=g.company.id)
                db.session.add(audit)
            form.populate_obj(audit)
            db.session.flush()
            log_action("audit.update" if old else "audit.create", "audit", audit.id, old=old,
                       new=snapshot(audit, AUDIT_FIELDS))
            return _commit("Auditoria gravada.", "audit.detail", audit_id=audit.id)
    return render_template("audit/audit_form.html", form=form, audit=audit)


@bp.get("/<int:audit_id>")
@permission_required("audit.view")
def detail(audit_id):
    audit = get_scoped_or_404(Audit, audit_id)
    return render_template("audit/detail.html", a=audit, program_form=ProgramForm(), task_form=_task_form(),
                           documents=attachments(g.company.id, "audit", audit.id), today=today())


def _task_form(task=None):
    form = TaskForm(obj=task)
    form.responsible_id.choices = choices.company_users(optional=True, permission="audit.manage")
    return form


@bp.post("/<int:audit_id>/programas")
@permission_required("audit.manage")
def program_new(audit_id):
    audit = get_scoped_or_404(Audit, audit_id)
    form = ProgramForm()
    if form.validate_on_submit():
        p = AuditProgram(audit_id=audit.id, title=form.title.data, objective=form.objective.data)
        db.session.add(p)
        db.session.flush()
        log_action("audit.program", "audit_program", p.id, new={"title": p.title})
        return _commit("Programa criado.", "audit.detail", audit_id=audit.id)
    flash("Indique o título do programa.", "danger")
    return redirect(url_for("audit.detail", audit_id=audit.id))


@bp.post("/programas/<int:program_id>/tarefas")
@bp.post("/tarefas/<int:task_id>")
@permission_required("audit.manage")
def task_save(program_id=None, task_id=None):
    task = _get(AuditTask, task_id) if task_id else None
    program = task.program if task else _get(AuditProgram, program_id)
    form = _task_form(task)
    if form.validate_on_submit():
        if task is None:
            task = AuditTask(program_id=program.id)
            db.session.add(task)
        form.populate_obj(task)
        db.session.flush()
        log_action("audit.task", "audit_task", task.id, new={"status": task.status})
        return _commit("Procedimento gravado.", "audit.detail", audit_id=program.audit_id)
    flash("Dados do procedimento inválidos.", "danger")
    return redirect(url_for("audit.detail", audit_id=program.audit_id))


@bp.get("/tarefas/<int:task_id>")
@permission_required("audit.manage")
def task_edit(task_id):
    task = _get(AuditTask, task_id)
    return render_template("audit/task_form.html", form=_task_form(task), task=task)


# ================================================================ papéis de trabalho

@bp.route("/<int:audit_id>/papeis/novo", methods=["GET", "POST"])
@permission_required("audit.manage")
def workpaper_new(audit_id):
    audit = get_scoped_or_404(Audit, audit_id)
    form = WorkpaperForm()
    if form.validate_on_submit():
        if AuditWorkpaper.query.filter_by(audit_id=audit.id, reference=form.reference.data.strip()).first():
            flash("Referência já usada nesta auditoria.", "danger")
        else:
            wp = AuditWorkpaper(audit_id=audit.id, reference=form.reference.data.strip(), title=form.title.data,
                                content=form.content.data, cross_refs=form.cross_refs.data,
                                prepared_by_id=current_user.id)
            db.session.add(wp)
            db.session.flush()
            log_action("workpaper.create", "audit_workpaper", wp.id, new={"ref": wp.reference})
            return _commit("Papel de trabalho criado.", "audit.workpaper", wp_id=wp.id)
    return render_template("audit/workpaper_form.html", form=form, audit=audit, wp=None)


@bp.route("/papeis/<int:wp_id>", methods=["GET", "POST"])
@permission_required("audit.view")
def workpaper(wp_id):
    wp = _get(AuditWorkpaper, wp_id)
    form = WorkpaperForm(obj=wp)
    if request.method == "POST":
        if not current_user.can("audit.manage"):
            abort(403)
        if form.validate_on_submit():
            try:
                svc.save_workpaper(wp, current_user, form.title.data, form.content.data, form.cross_refs.data,
                                   g.company.id)
                return _commit(f"Gravado (versão {wp.version}).", "audit.workpaper", wp_id=wp.id)
            except AccountingError as exc:
                db.session.rollback()
                flash(str(exc), "danger")
    evidence = AuditEvidence.query.filter_by(workpaper_id=wp.id).all()
    return render_template("audit/workpaper.html", wp=wp, form=form, evidence=evidence,
                           documents=attachments(g.company.id, "audit_workpaper", wp.id))


@bp.post("/papeis/<int:wp_id>/<action>")
@permission_required("audit.manage")
def workpaper_action(wp_id, action):
    wp = _get(AuditWorkpaper, wp_id)
    try:
        if action == "submeter":
            svc.submit_workpaper(wp, current_user, g.company.id)
            msg = "Submetido para revisão."
        elif action in ("aprovar", "devolver"):
            if not current_user.can("audit.opinion"):
                abort(403)
            svc.review_workpaper(wp, current_user, action == "aprovar", request.form.get("notes"), g.company.id)
            msg = "Revisão registada."
        else:
            abort(404)
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("audit.workpaper", wp_id=wp.id))
    return _commit(msg, "audit.workpaper", wp_id=wp.id)


# ================================================================ constatações

@bp.route("/<int:audit_id>/constatacoes/nova", methods=["GET", "POST"])
@bp.route("/constatacoes/<int:finding_id>/editar", methods=["GET", "POST"])
@permission_required("audit.manage")
def finding_form(audit_id=None, finding_id=None):
    finding = _get(AuditFinding, finding_id) if finding_id else None
    audit = finding.audit if finding else get_scoped_or_404(Audit, audit_id)
    if finding and finding.status == "closed":
        flash("Constatações encerradas não podem ser alteradas.", "warning")
        return redirect(url_for("audit.finding", finding_id=finding.id))
    form = FindingForm(obj=finding)
    if request.method == "GET" and finding is None:
        form.code.data = f"C{len(audit.findings) + 1:02d}"
    if form.validate_on_submit():
        clash = AuditFinding.query.filter(AuditFinding.audit_id == audit.id, AuditFinding.code == form.code.data.strip())
        if finding:
            clash = clash.filter(AuditFinding.id != finding.id)
        if clash.first():
            flash("Código já usado nesta auditoria.", "danger")
        else:
            old = snapshot(finding, FINDING_FIELDS) if finding else None
            if finding is None:
                finding = AuditFinding(audit_id=audit.id)
                db.session.add(finding)
            form.populate_obj(finding)
            db.session.flush()
            log_action("finding.update" if old else "finding.create", "audit_finding", finding.id, old=old,
                       new=snapshot(finding, FINDING_FIELDS))
            return _commit("Constatação gravada.", "audit.finding", finding_id=finding.id)
    return render_template("audit/finding_form.html", form=form, audit=audit, finding=finding)


@bp.get("/constatacoes/<int:finding_id>")
@permission_required("audit.view")
def finding(finding_id):
    f = _get(AuditFinding, finding_id)
    rform = ResponseForm(obj=f)
    return render_template("audit/finding.html", f=f, rform=rform, transitions=svc.allowed_transitions(f, current_user),
                           statuses=FINDING_STATUSES, documents=attachments(g.company.id, "audit_finding", f.id),
                           company_docs=scoped(Document).filter_by(is_latest=True).order_by(Document.created_at.desc())
                           .limit(100).all())


@bp.post("/constatacoes/<int:finding_id>/resposta")
@permission_required("audit.respond")
def finding_response(finding_id):
    f = _get(AuditFinding, finding_id)
    if f.status not in ("confirmed", "implementing"):
        flash("A resposta da gestão é registada após a confirmação da constatação.", "warning")
        return redirect(url_for("audit.finding", finding_id=f.id))
    form = ResponseForm()
    if form.validate_on_submit():
        form.populate_obj(f)
        log_action("finding.response", "audit_finding", f.id, new={"responsible": f.responsible})
        return _commit("Resposta da gestão registada.", "audit.finding", finding_id=f.id)
    flash("Preencha a resposta e a acção correctiva.", "danger")
    return redirect(url_for("audit.finding", finding_id=f.id))


@bp.post("/constatacoes/<int:finding_id>/estado")
@login_required
def finding_status(finding_id):
    f = _get(AuditFinding, finding_id)
    try:
        svc.transition_finding(f, current_user, request.form.get("status"), request.form.get("notes"), g.company.id)
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(url_for("audit.finding", finding_id=f.id))
    return _commit(f"Estado: {f.status_label}.", "audit.finding", finding_id=f.id)


@bp.post("/constatacoes/<int:finding_id>/accoes")
@permission_required("audit.manage")
def recommendation_new(finding_id):
    f = _get(AuditFinding, finding_id)
    text = (request.form.get("text") or "").strip()
    if not text:
        flash("Descreva a acção.", "danger")
        return redirect(url_for("audit.finding", finding_id=f.id))
    db.session.add(AuditRecommendation(finding_id=f.id, text=text[:3000], owner=request.form.get("owner"),
                                       due_date=parse_date(request.form.get("due_date"))))
    log_action("finding.recommendation", "audit_finding", f.id, new={"text": text[:200]})
    return _commit("Acção de seguimento registada.", "audit.finding", finding_id=f.id)


@bp.post("/accoes/<int:rec_id>")
@login_required
def recommendation_update(rec_id):
    rec = db.session.get(AuditRecommendation, rec_id)
    if rec is None:
        abort(404)
    _audit_of(rec.finding)
    if not (current_user.can("audit.respond") or current_user.can("audit.manage")):
        abort(403)
    status = request.form.get("status")
    if status not in ("pending", "in_progress", "done"):
        abort(400)
    rec.status = status
    rec.completed_at = today() if status == "done" else None
    log_action("finding.recommendation_status", "audit_recommendation", rec.id, new={"status": status})
    return _commit("Acção actualizada.", "audit.finding", finding_id=rec.finding_id)


@bp.post("/constatacoes/<int:finding_id>/evidencias")
@permission_required("audit.manage")
def evidence_new(finding_id):
    f = _get(AuditFinding, finding_id)
    desc = (request.form.get("description") or "").strip()
    doc_id = request.form.get("document_id", type=int)
    if doc_id:
        get_scoped_or_404(Document, doc_id)
    if not desc:
        flash("Descreva a evidência.", "danger")
        return redirect(url_for("audit.finding", finding_id=f.id))
    db.session.add(AuditEvidence(audit_id=f.audit_id, finding_id=f.id, description=desc[:500],
                                 document_id=doc_id, status="received" if doc_id else "requested",
                                 requested_by_id=current_user.id))
    log_action("finding.evidence", "audit_finding", f.id, new={"description": desc[:200], "document": doc_id})
    return _commit("Evidência registada." if doc_id else "Pedido de evidência registado.", "audit.finding",
                   finding_id=f.id)


@bp.post("/evidencias/<int:ev_id>/documento")
@permission_required("audit.manage")
def evidence_attach(ev_id):
    ev = db.session.get(AuditEvidence, ev_id)
    if ev is None:
        abort(404)
    _audit_of(ev.finding)
    doc = get_scoped_or_404(Document, request.form.get("document_id", type=int))
    ev.document_id, ev.status = doc.id, "received"
    log_action("finding.evidence_received", "audit_evidence", ev.id, new={"document": doc.id})
    return _commit("Evidência associada.", "audit.finding", finding_id=ev.finding_id)


# ================================================================ relatório e parecer

@bp.route("/<int:audit_id>/relatorio", methods=["GET", "POST"])
@permission_required("audit.view")
def report(audit_id):
    audit = get_scoped_or_404(Audit, audit_id)
    rep = audit.report
    form = ReportForm(obj=rep)
    if request.method == "POST":
        if not current_user.can("audit.manage"):
            abort(403)
        if rep is not None and rep.status == "approved":
            flash("O relatório aprovado não pode ser alterado.", "warning")
        elif form.validate_on_submit():
            if rep is None:
                rep = AuditReport(audit_id=audit.id, prepared_by_id=current_user.id)
                db.session.add(rep)
            form.populate_obj(rep)
            rep.opinion_type = rep.opinion_type or None
            if request.form.get("action") == "template" and rep.opinion_type:
                rep.opinion_text = svc.opinion_template(rep.opinion_type, audit, g.company)
            if request.form.get("action") == "submit":
                rep.status = "review"
            db.session.flush()
            log_action("report.save", "audit_report", rep.id, new={"status": rep.status, "opinion": rep.opinion_type})
            return _commit("Relatório gravado.", "audit.report", audit_id=audit.id)
    return render_template("audit/report.html", a=audit, rep=rep, form=form, opinion_types=OPINION_TYPES,
                           findings=audit.findings)


@bp.post("/<int:audit_id>/relatorio/aprovar")
@permission_required("audit.opinion")
def report_approve(audit_id):
    audit = get_scoped_or_404(Audit, audit_id)
    if audit.report is None:
        abort(404)
    try:
        svc.approve_report(audit.report, current_user, g.company.id)
    except AccountingError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("audit.report", audit_id=audit.id))
    return _commit("Relatório e parecer aprovados pelo auditor autorizado.", "audit.report", audit_id=audit.id)


@bp.post("/<int:audit_id>/relatorio/devolver")
@permission_required("audit.opinion")
def report_return(audit_id):
    audit = get_scoped_or_404(Audit, audit_id)
    if audit.report is None or audit.report.status != "review":
        abort(400)
    audit.report.status = "draft"
    log_action("report.return", "audit_report", audit.report.id, details=request.form.get("notes"))
    return _commit("Relatório devolvido para revisão.", "audit.report", audit_id=audit.id)


@bp.get("/<int:audit_id>/relatorio/pdf")
@permission_required("audit.view")
def report_pdf(audit_id):
    audit = get_scoped_or_404(Audit, audit_id)
    if audit.report is None:
        abort(404)
    return Response(audit_report_pdf(audit, audit.report, g.company, audit.findings), mimetype="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="relatorio-{audit.code}.pdf"'})


# ================================================================ controlos internos

register(bp, Crud(
    name="controls", model=InternalControl, form_cls=ControlForm, title="Controlo interno",
    title_plural="Controlos internos", url="/controlos", section="Auditoria", icon="shield-check",
    view_perm="risks.view", manage_perm="risks.manage", search=("name", "code", "owner"),
    order=lambda: [InternalControl.code], choices={"risk_id": choices.risks},
    columns=[("Código", "code"), ("Controlo", "name"), ("Tipo", "type_label"),
             ("Risco", lambda c: c.risk.code if c.risk else ""), ("Responsável", "owner"),
             ("Último teste", "last_test_date", "date"), ("Eficácia", "effectiveness_label")]))


# ================================================================ irregularidades

@bp.get("/irregularidades")
@permission_required("irregularities.view")
def irregularities():
    status = request.args.get("status", "")
    risk = request.args.get("risco", "")
    rule = request.args.get("regra", "")
    query = scoped(Irregularity)
    if status in IRREGULARITY_STATUSES:
        query = query.filter(Irregularity.status == status)
    if risk in RISK_LEVELS:
        query = query.filter(Irregularity.risk_level == risk)
    if rule:
        query = query.filter(Irregularity.rule == rule)
    query = query.order_by(Irregularity.detected_at.desc())
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, "irregularidades", "Indícios de irregularidade",
                              ["Código", "Data", "Regra", "Descrição", "Risco", "Estado", "Responsável"],
                              [(i.code, i.detected_at.strftime("%d/%m/%Y"), i.rule, i.title, i.risk_label,
                                i.status_label, i.assigned_to.name if i.assigned_to else "") for i in query.all()])
    from app.services.irregularities import RULES
    page = query.paginate(page=request.args.get("page", 1, type=int), per_page=30, error_out=False)
    by_rule = dict(db.session.query(Irregularity.rule, db.func.count()).filter(
        Irregularity.company_id == g.company.id, Irregularity.status.in_(("open", "analysis"))).group_by(
        Irregularity.rule).all())
    return render_template("audit/irregularities.html", page=page, status=status, risk=risk, rule=rule,
                           statuses=IRREGULARITY_STATUSES, risks=RISK_LEVELS, rules=RULES, by_rule=by_rule,
                           users=choices.company_users(permission="irregularities.manage"))


@bp.post("/irregularidades/executar")
@permission_required("irregularities.manage")
def irregularities_run():
    new, detected, sent, _ = run_all_checks(g.company, current_user)
    db.session.commit()
    flash(f"Detecção concluída: {detected} indício(s) avaliado(s), {new} novo(s); {sent} notificação(ões) enviada(s).",
          "success")
    return redirect(url_for("audit.irregularities"))


@bp.post("/irregularidades/<int:irr_id>")
@permission_required("irregularities.manage")
def irregularity_update(irr_id):
    irr = get_scoped_or_404(Irregularity, irr_id)
    status = request.form.get("status")
    if status not in IRREGULARITY_STATUSES:
        abort(400)
    notes = (request.form.get("notes") or "").strip()
    if status in ("confirmed", "dismissed") and len(notes) < 10:
        flash("Registe a fundamentação da análise (mínimo 10 caracteres).", "danger")
        return redirect(url_for("audit.irregularities"))
    old = {"status": irr.status}
    irr.status = status
    irr.assigned_to_id = request.form.get("assigned_to_id", type=int) or irr.assigned_to_id or current_user.id
    if notes:
        irr.resolution_notes = notes
    irr.resolved_at = utcnow() if status in ("confirmed", "dismissed") else None
    log_action("irregularity.update", "irregularity", irr.id, old=old, new={"status": status}, details=notes)
    return _commit(f"{irr.code}: {irr.status_label}.", "audit.irregularities")
