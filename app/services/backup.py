"""Cópia de segurança dos dados de uma empresa (JSON comprimido).

Inclui os registos da base de dados; não inclui palavras-passe, segredos 2FA nem o conteúdo dos ficheiros
anexados (esses estão no armazenamento de documentos). Não substitui as cópias da própria base de dados.
"""
import datetime as dt
import gzip
import json

from sqlalchemy import select

from app.extensions import db
from app.utils.dates import today

SECRET_COLUMNS = {"password_hash", "totp_secret"}
SKIP_TABLES = {"login_attempts", "roles", "permissions", "role_permissions"}


def export_company(company) -> bytes:
    data, ids = {}, {}
    for table in db.metadata.sorted_tables:
        if table.name in SKIP_TABLES:
            continue
        if table.name == "companies":
            condition = table.c.id == company.id
        elif "company_id" in table.c:
            condition = table.c.company_id == company.id
        else:
            # tabela filha: limitada pelas linhas já exportadas da tabela-mãe
            parent = next(((fk.parent, fk.column.table.name) for fk in sorted(table.foreign_keys, key=str)
                           if not fk.parent.nullable and fk.column.table.name in ids), None)
            if parent is None:
                continue
            condition = parent[0].in_(ids[parent[1]])
        rows = [dict(r) for r in db.session.execute(select(table).where(condition)).mappings()]
        if "id" in table.c:
            ids[table.name] = [r["id"] for r in rows]
        data[table.name] = [{k: v for k, v in r.items() if k not in SECRET_COLUMNS} for r in rows]
    payload = {"system": "FINANCE PRO", "company": company.name, "date": today().isoformat(), "tables": data}

    def encode(value):
        return value.isoformat() if isinstance(value, (dt.date, dt.datetime)) else str(value)

    return gzip.compress(json.dumps(payload, default=encode, ensure_ascii=False).encode("utf-8"))
