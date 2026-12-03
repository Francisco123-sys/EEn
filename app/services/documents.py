"""Gestão documental com armazenamento persistente.

- Produção: armazenamento de objectos compatível com S3 (Cloudflare R2, AWS S3…) quando S3_BUCKET está definido.
- Desenvolvimento: disco local (DOCUMENTS_DIR, por omissão instance/documents).
O disco do Render é efémero: em produção configure sempre S3_*.
"""
import hashlib
import os
import uuid

from flask import current_app

from app.extensions import db
from app.models import Document
from app.services.accounting import AccountingError
from app.services.audit_service import log_action

ALLOWED = {
    # extensão: (mime, verificação de assinatura)
    "pdf": ("application/pdf", lambda b: b.startswith(b"%PDF-")),
    "png": ("image/png", lambda b: b.startswith(b"\x89PNG\r\n\x1a\n")),
    "jpg": ("image/jpeg", lambda b: b.startswith(b"\xff\xd8\xff")),
    "jpeg": ("image/jpeg", lambda b: b.startswith(b"\xff\xd8\xff")),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", lambda b: b.startswith(b"PK\x03\x04")),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             lambda b: b.startswith(b"PK\x03\x04")),
    "csv": ("text/csv", lambda b: _is_text(b)),
    "txt": ("text/plain", lambda b: _is_text(b)),
}
MAX_SIZE = 10 * 1024 * 1024


def _is_text(data):
    try:
        data[:4096].decode("utf-8")
        return b"\x00" not in data[:4096]
    except UnicodeDecodeError:
        return False


class LocalStorage:
    def __init__(self, root):
        self.root = root
        os.makedirs(root, exist_ok=True)

    def _path(self, key):
        path = os.path.abspath(os.path.join(self.root, key))
        if not path.startswith(os.path.abspath(self.root)):
            raise ValueError("Chave inválida")
        return path

    def put(self, key, data, mime):
        path = self._path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)

    def get(self, key):
        with open(self._path(key), "rb") as fh:
            return fh.read()


class S3Storage:  # pragma: no cover - requer credenciais
    def __init__(self, cfg):
        import boto3
        self.bucket = cfg["S3_BUCKET"]
        self.client = boto3.client("s3", endpoint_url=cfg.get("S3_ENDPOINT_URL") or None,
                                   aws_access_key_id=cfg.get("S3_ACCESS_KEY_ID"),
                                   aws_secret_access_key=cfg.get("S3_SECRET_ACCESS_KEY"),
                                   region_name=cfg.get("S3_REGION") or "auto")

    def put(self, key, data, mime):
        # R2 e AWS S3 cifram os objectos em repouso por omissão.
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=mime)

    def get(self, key):
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()


def storage():
    cfg = current_app.config
    if cfg.get("S3_BUCKET"):
        return S3Storage(cfg)
    if not cfg.get("DOCUMENTS_DIR") and not cfg.get("ALLOW_LOCAL_DOCUMENTS"):
        # Em produção nunca gravar no disco efémero do servidor.
        raise AccountingError("Armazenamento persistente de documentos não configurado (defina S3_BUCKET ou "
                              "DOCUMENTS_DIR num disco persistente).")
    return LocalStorage(cfg.get("DOCUMENTS_DIR") or os.path.join(current_app.instance_path, "documents"))


def validate_upload(filename, data):
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED:
        raise AccountingError("Tipo de ficheiro não permitido. Use PDF, PNG, JPG, XLSX, DOCX, CSV ou TXT.")
    if not data:
        raise AccountingError("O ficheiro está vazio.")
    if len(data) > MAX_SIZE:
        raise AccountingError("O ficheiro excede 10 MB.")
    mime, check = ALLOWED[ext]
    if not check(data):
        raise AccountingError("O conteúdo do ficheiro não corresponde à extensão indicada.")
    return mime


def save_document(company_id, user, file_storage, title, category, entity_type=None, entity_id=None,
                  description=None, replaces: Document | None = None):
    from werkzeug.utils import secure_filename
    filename = secure_filename(file_storage.filename or "") or "ficheiro"
    data = file_storage.read(MAX_SIZE + 1)
    mime = validate_upload(filename, data)
    key = f"{company_id}/{uuid.uuid4().hex}/{filename}"
    storage().put(key, data, mime)
    doc = Document(company_id=company_id, title=(title or filename)[:200], category=category,
                   description=(description or "")[:500] or None, filename=filename[:255], storage_key=key,
                   mime_type=mime, size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                   entity_type=entity_type, entity_id=entity_id, uploaded_by_id=user.id)
    if replaces is not None:
        if replaces.company_id != company_id:
            raise AccountingError("Documento inválido.")
        root_id = replaces.root_id or replaces.id
        latest = Document.query.filter((Document.root_id == root_id) | (Document.id == root_id)).all()
        for d in latest:
            d.is_latest = False
        doc.root_id = root_id
        doc.version = max(d.version for d in latest) + 1
        doc.entity_type, doc.entity_id = replaces.entity_type, replaces.entity_id
        doc.category = replaces.category
    db.session.add(doc)
    db.session.flush()
    duplicate = Document.query.filter(Document.company_id == company_id, Document.sha256 == doc.sha256,
                                      Document.id != doc.id).first()
    log_action("document.upload", "document", doc.id,
               new={"title": doc.title, "entity": f"{entity_type}:{entity_id}", "version": doc.version,
                    "sha256": doc.sha256}, user=user, company_id=company_id)
    return doc, duplicate


def versions(doc: Document):
    root_id = doc.root_id or doc.id
    return Document.query.filter((Document.root_id == root_id) | (Document.id == root_id)).order_by(
        Document.version.desc()).all()


def attachments(company_id, entity_type, entity_id):
    return Document.query.filter_by(company_id=company_id, entity_type=entity_type, entity_id=entity_id,
                                    is_latest=True).order_by(Document.created_at.desc()).all()
