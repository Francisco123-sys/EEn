"""Geração de PDF (fpdf2): tabelas genéricas, facturas, recibos, recibos de salário e relatórios de auditoria."""
from decimal import Decimal

from flask import g
from fpdf import FPDF

from app.utils.money import format_money

NAVY = (15, 23, 42)
BLUE = (37, 99, 235)
GREY = (100, 116, 139)
LIGHT = (241, 245, 249)

_REPL = {"—": "-", "–": "-", "’": "'", "‘": "'", "“": '"', "”": '"', "…": "...", "€": "EUR", "≠": "!=", "→": "->",
         "←": "<-", "≤": "<=", "≥": ">=", "×": "x", "−": "-", "•": "-", " ": " ", "✓": "v"}


def t(text):
    """As fontes base do PDF usam Latin-1: substitui caracteres fora desse conjunto."""
    if text is None:
        return ""
    s = str(text)
    for k, v in _REPL.items():
        s = s.replace(k, v)
    return s.encode("latin-1", "replace").decode("latin-1")


def m(value, show_currency=True):
    company = g.get("company")
    return t(format_money(value, company.currency if company else "MZN", show_currency))


class Doc(FPDF):
    def __init__(self, title, orientation="P", draft_mark=None):
        super().__init__(orientation=orientation, unit="mm", format="A4")
        self.doc_title = title
        self.draft_mark = draft_mark
        self.set_auto_page_break(True, margin=18)
        self.set_margins(14, 14, 14)
        self.alias_nb_pages()
        self.add_page()

    def header(self):
        company = g.get("company")
        self.set_font("Helvetica", "B", 12)
        self.set_text_color(*NAVY)
        self.cell(0, 6, t(company.name if company else "FINANCE PRO"), new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*GREY)
        if company:
            self.cell(0, 4, t(f"NUIT {company.nuit}" + (f"  |  {company.address}" if company.address else "")),
                      new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*BLUE)
        self.set_line_width(0.6)
        self.line(self.l_margin, self.get_y() + 2, self.w - self.r_margin, self.get_y() + 2)
        self.ln(5)
        if self.draft_mark:
            self.set_font("Helvetica", "B", 9)
            self.set_text_color(220, 38, 38)
            self.cell(0, 5, t(self.draft_mark), align="R", new_x="LMARGIN", new_y="NEXT")
        if company and company.is_demo:
            self.set_font("Helvetica", "B", 8)
            self.set_text_color(180, 83, 9)
            self.cell(0, 4, "DOCUMENTO DE DEMONSTRACAO - DADOS FICTICIOS", align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "", 7)
        self.set_text_color(*GREY)
        self.cell(0, 5, t(f"{self.doc_title}  |  Gerado pelo FINANCE PRO  |  Página {self.page_no()}/{{nb}}"),
                  align="C")

    def h1(self, text):
        self.set_font("Helvetica", "B", 15)
        self.set_text_color(*NAVY)
        self.multi_cell(0, 8, t(text), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self.ln(1)

    def h2(self, text):
        self.ln(2)
        self.set_font("Helvetica", "B", 11)
        self.set_text_color(*BLUE)
        self.multi_cell(0, 6, t(text), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)

    def para(self, text, size=9):
        self.set_font("Helvetica", "", size)
        self.multi_cell(0, 4.6, t(text or "-"), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def kv(self, pairs, label_w=45):
        for k, v in pairs:
            self.set_font("Helvetica", "B", 8.5)
            self.cell(label_w, 5, t(k))
            self.set_font("Helvetica", "", 8.5)
            self.multi_cell(0, 5, t(v), new_x="LMARGIN", new_y="NEXT")

    def table(self, header, rows, widths=None, aligns=None, bold_last=False, font=8):
        avail = self.w - self.l_margin - self.r_margin
        widths = widths or [avail / len(header)] * len(header)
        scale = avail / sum(widths)
        widths = [w * scale for w in widths]
        aligns = aligns or ["L"] * len(header)
        self.set_font("Helvetica", "B", font)
        self.set_fill_color(*NAVY)
        self.set_text_color(255, 255, 255)
        for w, h in zip(widths, header):
            self.cell(w, 6, t(h), border=0, fill=True, align="C")
        self.ln()
        self.set_text_color(0, 0, 0)
        for i, row in enumerate(rows):
            last = bold_last and i == len(rows) - 1
            self.set_font("Helvetica", "B" if last else "", font)
            self.set_fill_color(*LIGHT)
            fill = i % 2 == 1 or last
            if self.get_y() > self.h - 24:
                self.add_page()
            for w, v, a in zip(widths, row, aligns):
                text = m(v, False) if isinstance(v, Decimal) else t(v)
                max_chars = int(w / (font * 0.19)) if a == "L" else 99
                if len(text) > max_chars:
                    text = text[:max_chars - 1] + "."
                self.cell(w, 5.2, text, border=0, fill=fill, align="R" if isinstance(v, Decimal) else a)
            self.ln()

    def output_bytes(self):
        return bytes(self.output())


def table_pdf(title, header, rows):
    landscape = len(header) > 6
    pdf = Doc(title, "L" if landscape else "P")
    pdf.h1(title)
    pdf.table(header, rows)
    return pdf.output_bytes()


def invoice_pdf(inv):
    mark = None if inv.status not in ("draft", "cancelled") else (
        "RASCUNHO - SEM VALIDADE" if inv.status == "draft" else "DOCUMENTO ANULADO")
    pdf = Doc(f"{inv.type_label} {inv.number or ''}", draft_mark=mark)
    pdf.h1(f"{inv.type_label} {inv.number or '(rascunho)'}")
    y = pdf.get_y()
    pdf.kv([("Data", inv.date.strftime("%d/%m/%Y")), ("Vencimento", inv.due_date.strftime("%d/%m/%Y")),
            ("Moeda", inv.currency)] + ([("Referente a", inv.related.number)] if inv.related else []))
    pdf.set_xy(110, y)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(0, 5, "Cliente", new_x="LMARGIN", new_y="NEXT")
    for line in (inv.client.name, f"NUIT: {inv.client.nuit or '-'}", inv.client.address or "", inv.client.email or ""):
        pdf.set_x(110)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(0, 4.5, t(line), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    rows = [(i.description, f"{i.quantity:.2f}".rstrip("0").rstrip("."), i.unit_price, f"{i.discount_pct:.0f}%",
             f"{i.tax_rate:.2f}%", i.net, i.tax_amount) for i in inv.items]
    pdf.table(["Descrição", "Qtd.", "Preço unit.", "Desc.", "Imposto", "Líquido", "Imposto"], rows,
              widths=[70, 14, 26, 14, 18, 26, 22], aligns=["L", "R", "R", "R", "R", "R", "R"])
    pdf.ln(3)
    for label, value, bold in (("Subtotal", inv.subtotal, False), ("Descontos", -inv.discount_total, False),
                               ("Impostos", inv.tax_total, False), ("TOTAL", inv.total, True)):
        pdf.set_x(120)
        pdf.set_font("Helvetica", "B" if bold else "", 10 if bold else 9)
        pdf.cell(40, 6, t(label))
        pdf.cell(0, 6, m(value), align="R", new_x="LMARGIN", new_y="NEXT")
    if inv.notes:
        pdf.h2("Observações")
        pdf.para(inv.notes)
    pdf.ln(4)
    pdf.set_font("Helvetica", "I", 7)
    pdf.set_text_color(*GREY)
    pdf.multi_cell(0, 3.5, t("Documento processado por software não certificado pela Autoridade Tributária. A emissão "
                             "fiscal definitiva deve respeitar os requisitos legais e as certificações aplicáveis."))
    return pdf.output_bytes()


def receipt_pdf(p):
    pdf = Doc(f"Recibo {p.number}", draft_mark="ANULADO" if p.status == "cancelled" else None)
    pdf.h1(("Recibo " if p.direction == "in" else "Comprovativo de pagamento ") + p.number)
    pdf.kv([("Data", p.date.strftime("%d/%m/%Y")), ("Entidade", p.partner.name if p.partner else "-"),
            ("NUIT", (p.partner.nuit if p.partner else None) or "-"), ("Valor", m(p.amount)),
            ("Meio", p.method_label), ("Conta", p.bank_account.name), ("Referência", p.reference or "-"),
            ("Documento liquidado", (p.invoice.number if p.invoice else (p.expense.number if p.expense else "-")))])
    pdf.ln(18)
    pdf.cell(0, 5, "_______________________________", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 5, "Assinatura", align="C")
    return pdf.output_bytes()


def payslip_pdf(item, payroll):
    e = item.employee
    pdf = Doc(f"Recibo de salário {payroll.label}")
    pdf.h1(f"Recibo de salário - {payroll.label}")
    pdf.kv([("Colaborador", f"{e.code} - {e.name}"), ("Cargo", e.position), ("NUIT", e.nuit or "-"),
            ("N.º INSS", e.inss_number or "-"), ("Departamento", e.department.name if e.department else "-")])
    pdf.ln(3)
    rows = [("Salário base", item.base_salary, ""), ("Subsídios", item.allowances, ""),
            (f"Horas extraordinárias ({item.overtime_hours} h)", item.overtime_amount, ""),
            (f"Faltas ({item.absence_days} dias)", "", item.absence_deduction),
            ("INSS (trabalhador)", "", item.inss_employee), ("IRPS (retenção)", "", item.irps),
            ("Outros descontos", "", item.other_deductions),
            ("Adiantamento salarial", "", item.advance_deduction)]
    rows = [(a, b if b != "" else "", c if c != "" else "") for a, b, c in rows]
    rows.append(("Salário bruto / líquido", item.gross, item.net))
    pdf.table(["Rubrica", "Abonos", "Descontos"], rows, widths=[100, 40, 40], aligns=["L", "R", "R"], bold_last=True)
    pdf.ln(4)
    pdf.para(f"Encargo da entidade (INSS): {format_money(item.inss_employer)}. Valor líquido a receber: "
             f"{format_money(item.net)}.")
    if payroll.calc_warnings:
        pdf.set_text_color(180, 83, 9)
        pdf.para("Atenção: " + " ".join(payroll.calc_warnings), size=7.5)
    return pdf.output_bytes()


def audit_report_pdf(audit, report, company, findings):
    mark = None if report.status == "approved" else "MINUTA - SUJEITA A REVISAO E ASSINATURA DO AUDITOR"
    pdf = Doc(f"Relatório de auditoria {audit.code}", draft_mark=mark)
    # capa
    pdf.ln(40)
    pdf.set_font("Helvetica", "B", 22)
    pdf.set_text_color(*NAVY)
    pdf.multi_cell(0, 11, t("Relatório de Auditoria"), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 14)
    pdf.multi_cell(0, 8, t(audit.title), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)
    pdf.set_font("Helvetica", "", 10)
    for line in (company.name, f"NUIT {company.nuit}", f"{audit.code} | {audit.type_label}",
                 f"{audit.start_date:%d/%m/%Y} a {audit.end_date:%d/%m/%Y}"):
        pdf.cell(0, 6, t(line), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0, 0, 0)
    # índice
    pdf.add_page()
    sections = ["1. Sumário executivo", "2. Objectivos", "3. Âmbito", "4. Metodologia", "5. Limitações",
                "6. Constatações, evidências, riscos e recomendações", "7. Resposta da gestão e plano de acção",
                "8. Conclusões", "9. Parecer", "10. Assinaturas"]
    pdf.h1("Índice")
    for s in sections:
        pdf.para(s, 10)
    pdf.add_page()
    pdf.h2(sections[0]); pdf.para(report.executive_summary)
    pdf.h2(sections[1]); pdf.para(audit.objectives)
    pdf.h2(sections[2]); pdf.para(audit.scope)
    pdf.h2(sections[3]); pdf.para(audit.methodology)
    pdf.h2(sections[4]); pdf.para(report.limitations)
    pdf.h2(sections[5])
    if findings:
        pdf.table(["Código", "Constatação", "Risco", "Estado", "Prazo"],
                  [(f.code, f.title, f.risk_label, f.status_label, f.due_date.strftime("%d/%m/%Y") if f.due_date else "-")
                   for f in findings], widths=[18, 90, 22, 30, 22])
        for f in findings:
            pdf.h2(f"{f.code} - {f.title} (risco {f.risk_label.lower()})")
            pdf.kv([("Critério", f.criteria or "-"), ("Condição", f.condition), ("Causa", f.cause or "-"),
                    ("Consequência", f.consequence or "-"), ("Recomendação", f.recommendation or "-"),
                    ("Evidências", "; ".join(ev.description for ev in f.evidence) or "-")], label_w=32)
    else:
        pdf.para("Não foram registadas constatações.")
    pdf.h2(sections[6])
    if findings:
        pdf.table(["Código", "Resposta da gestão", "Acção correctiva", "Responsável", "Prazo"],
                  [(f.code, f.management_response or "-", f.corrective_action or "-", f.responsible or "-",
                    f.due_date.strftime("%d/%m/%Y") if f.due_date else "-") for f in findings],
                  widths=[16, 60, 60, 28, 20])
    pdf.h2(sections[7]); pdf.para(report.conclusions)
    pdf.h2(sections[8])
    from app.models import OPINION_TYPES
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(0, 5, t(OPINION_TYPES.get(report.opinion_type, "Parecer não seleccionado")), new_x="LMARGIN", new_y="NEXT")
    pdf.para(report.opinion_text)
    pdf.h2(sections[9])
    pdf.ln(10)
    y = pdf.get_y()
    for x, label in ((14, "Auditor responsável"), (110, "Aprovação / revisão")):
        pdf.set_xy(x, y)
        pdf.cell(80, 5, "_________________________________", new_x="LMARGIN", new_y="NEXT")
        pdf.set_x(x)
        pdf.set_font("Helvetica", "", 8)
        pdf.cell(80, 5, t(label))
    if report.status == "approved":
        pdf.ln(10)
        pdf.para(f"Aprovado no sistema por {report.approved_by.name} em {report.approved_at:%d/%m/%Y}. "
                 "A validade do parecer depende da assinatura profissional.", 8)
    return pdf.output_bytes()
