"""Exportação de tabelas em CSV, Excel (XLSX) e PDF."""
import csv
import io
from decimal import Decimal

from flask import Response, g


def _safe_cell(value):
    """Evita injecção de fórmulas ao abrir o CSV no Excel."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r") and not _is_number(text):
        return "'" + text
    return text


def _is_number(text):
    try:
        float(text.replace(",", "."))
        return True
    except ValueError:
        return False


def csv_response(filename, header, rows):
    buf = io.StringIO()
    buf.write("﻿")  # BOM para o Excel reconhecer UTF-8
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_safe_cell(c) for c in row])
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def xlsx_bytes(title, header, rows):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = (title or "Relatório")[:31].replace("/", "-")
    company = g.get("company")
    ws.append([f"{company.name if company else ''} — {title}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append(list(header))
    for cell in ws[3]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0F172A")
        cell.alignment = Alignment(horizontal="center")
    for row in rows:
        out = []
        for v in row:
            if isinstance(v, Decimal):
                out.append(v)  # openpyxl grava Decimal como número sem perder precisão de 2 casas
            elif isinstance(v, str) and v[:1] in ("=", "+", "@"):
                out.append("'" + v)
            else:
                out.append(v)
        ws.append(out)
    for row in ws.iter_rows(min_row=4):
        for cell in row:
            if isinstance(cell.value, (Decimal, int, float)) and not isinstance(cell.value, bool):
                cell.number_format = "#,##0.00"
    for col in ws.columns:
        width = max((len(str(c.value)) for c in col if c.value is not None and c.row > 2), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 10), 60)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def table_response(fmt, filename, title, header, rows):
    """fmt: csv | xlsx | pdf"""
    rows = list(rows)
    if fmt == "xlsx":
        return Response(xlsx_bytes(title, header, rows),
                        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'})
    if fmt == "pdf":
        from app.utils.pdf import table_pdf
        return Response(table_pdf(title, header, rows), mimetype="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'})
    return csv_response(f"{filename}.csv", header, rows)
