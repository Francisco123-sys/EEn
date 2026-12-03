"""Gestão documental: carregamento, versões, pesquisa, pré-visualização e associação a operações."""
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.forms import DocumentForm
from app.models import DOCUMENT_CATEGORIES, Document
from app.services import documents as docs
from app.services.accounting import AccountingError
from app.services.audit_service import log_action
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("documents", __name__, url_prefix="/documentos")

# entidade -> (modelo, permissão para anexar, url de detalhe)
ENTITIES = {
    "invoice": ("Invoice", "finance.manage", "/financas/facturas/{}"),
    "expense": ("Expense", "finance.manage", "/financas/despesas/{}"),
    "payment": ("Payment", "finance.manage", "/financas/pagamentos/{}"),
    "client": ("Client", "finance.manage", "/financas/clientes/{}"),
    "supplier": ("Supplier", "finance.manage", "/financas/fornecedores/{}"),
    "journal_entry": ("JournalEntry", "accounting.create", "/contabilidade/lancamentos/{}"),
    "employee": ("Employee", "payroll.manage", "/salarios/colaboradores/{}"),
    "asset": ("Asset", "assets.manage", "/activos/{}"),
    "bank_account": ("BankAccount", "treasury.manage", "/tesouraria/contas/{}"),
    "tax_obligation": ("TaxObligation", "tax.manage", "/fiscal/obrigacoes"),
    "audit": ("Audit", "audit.manage", "/auditoria/{}"),
    "audit_finding": ("AuditFinding", "audit.manage", "/auditoria/constatacoes/{}"),
    "audit_workpaper": ("AuditWorkpaper", "audit.manage", "/auditoria/papeis/{}"),
}


def _entity_company_id(entity_type, entity_id):
    import app.models as models
    model = getattr(models, ENTITIES[entity_type][0])
    obj = db.session.get(model, entity_id)
    if obj is None:
        return None
    if hasattr(obj, "company_id"):
        return obj.company_id
    return obj.audit.company_id  # constatações e papéis de trabalho


def entity_link(doc):
    if doc.entity_type in ENTITIES and doc.entity_id:
        return ENTITIES[doc.entity_type][2].format(doc.entity_id)
    return None


@bp.before_request
@login_required
@company_required
def _guard():
    pass


@bp.get("/")
@permission_required("documents.view")
def index():
    q = request.args.get("q", "").strip()
    category = request.args.get("categoria", "")
    query = scoped(Document).filter(Document.is_latest.is_(True))
    if q:
        query = query.filter(or_(Document.title.ilike(f"%{q}%"), Document.filename.ilike(f"%{q}%"),
                                 Document.description.ilike(f"%{q}%")))
    if category in DOCUMENT_CATEGORIES:
        query = query.filter(Document.category == category)
    page = query.order_by(Document.created_at.desc()).paginate(page=request.args.get("page", 1, type=int),
                                                               per_page=25, error_out=False)
    return render_template("documents/index.html", page=page, q=q, category=category, categories=DOCUMENT_CATEGORIES,
                           form=DocumentForm(), entity_link=entity_link)


@bp.post("/carregar")
def upload():
    entity_type = request.form.get("entity_type") or None
    entity_id = request.form.get("entity_id", type=int)
    if entity_type:
        if entity_type not in ENTITIES or not entity_id:
            abort(400)
        if _entity_company_id(entity_type, entity_id) != g.company.id:
            abort(404)
        if not (current_user.can(ENTITIES[entity_type][1]) or current_user.can("documents.manage")):
            abort(403)
    elif not current_user.can("documents.manage"):
        abort(403)
    replaces = None
    if request.form.get("replaces"):
        replaces = get_scoped_or_404(Document, request.form.get("replaces", type=int))
        entity_type, entity_id = replaces.entity_type, replaces.entity_id
    file = request.files.get("file")
    back = request.form.get("next") or url_for("documents.index")
    if not back.startswith("/") or back.startswith("//"):
        back = url_for("documents.index")
    if not file or not file.filename:
        flash("Seleccione um ficheiro.", "danger")
        return redirect(back)
    category = request.form.get("category") or "Comprovativo"
    if category not in DOCUMENT_CATEGORIES:
        category = "Outro"
    try:
        doc, duplicate = docs.save_document(g.company.id, current_user, file, request.form.get("title"), category,
                                            entity_type, entity_id, request.form.get("description"), replaces)
        db.session.commit()
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(back)
    if duplicate:
        flash(f"Atenção: este ficheiro é idêntico a «{duplicate.title}» já carregado.", "warning")
    flash(f"Documento «{doc.title}» carregado (versão {doc.version}).", "success")
    return redirect(back)


@bp.get("/<int:doc_id>")
@permission_required("documents.view")
def detail(doc_id):
    doc = get_scoped_or_404(Document, doc_id)
    return render_template("documents/detail.html", doc=doc, versions=docs.versions(doc), link=entity_link(doc))


@bp.get("/<int:doc_id>/ficheiro")
def file(doc_id):
    doc = get_scoped_or_404(Document, doc_id)
    allowed = current_user.can("documents.view") or (
        doc.entity_type in ENTITIES and current_user.can(ENTITIES[doc.entity_type][1]))
    if doc.category == "Logótipo":
        allowed = True
    if not allowed:
        abort(403)
    try:
        data = docs.storage().get(doc.storage_key)
    except (OSError, AccountingError):
        abort(404)
    inline = request.args.get("download") != "1" and doc.is_previewable
    resp = Response(data, mimetype=doc.mime_type)
    resp.headers["Content-Disposition"] = f'{"inline" if inline else "attachment"}; filename="{doc.filename}"'
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
    if doc.category != "Logótipo":
        log_action("document.download", "document", doc.id, commit=True)
    return resp
