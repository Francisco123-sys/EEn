"""Stock e inventário: produtos, movimentos, compras de mercadorias e contagem física."""
import datetime as dt

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.extensions import db
from app.forms import ProductForm
from app.models import MOVEMENT_KINDS, Expense, Product, StockMovement, format_qty
from app.services import accounting as acc
from app.services import finance as fin
from app.services import stock as svc
from app.services.accounting import AccountingError
from app.services.settings import system_account
from app.utils import choices
from app.utils.crud import Crud, register
from app.utils.dates import parse_date, today
from app.utils.export import table_response
from app.utils.money import ZERO
from app.utils.security import company_required, get_scoped_or_404, permission_required, scoped

bp = Blueprint("stock", __name__, url_prefix="/stock")


@bp.before_request
@login_required
@company_required
def _guard():
    pass


def _validate_product(form, obj):
    sku = form.sku.data.strip()
    form.sku.data = sku
    clash = scoped(Product).filter(Product.sku == sku)
    if obj is not None:
        clash = clash.filter(Product.id != obj.id)
    errors = [f"Já existe um produto com o SKU «{sku}»."] if clash.first() else []
    if form.min_stock.data is None:
        form.min_stock.data = 0
    return errors


register(bp, Crud(
    name="products", model=Product, form_cls=ProductForm, title="Produto", title_plural="Produtos", url="/produtos",
    section="Stock", icon="package", view_perm="stock.view", manage_perm="stock.manage",
    search=("name", "sku", "barcode", "category"), order=lambda: [Product.name], detail_endpoint="product_detail",
    choices={"supplier_id": choices.suppliers, "tax_id": lambda: [choices.NONE] + choices.taxes(["IVA"])},
    validate=_validate_product,
    columns=[("Produto", "name"), ("SKU", "sku"), ("Categoria", "category"),
             ("Em stock", lambda p: p.quantity_label), ("Custo médio", "average_cost", "money"),
             ("Preço de venda", "sale_price", "money"), ("Valor em stock", "stock_value", "money"),
             ("Activo", "is_active", "bool")]))


@bp.get("/")
@permission_required("stock.view")
def index():
    products = scoped(Product).order_by(Product.name).all()
    total = sum((p.stock_value for p in products), ZERO)
    low = [p for p in products if p.is_low]
    ledger = None
    try:
        account = system_account(g.company.id, "inventory")
        debit, credit = acc.movements(g.company.id).get(account.id, (ZERO, ZERO))
        ledger = {"account": account, "balance": debit - credit, "difference": debit - credit - total}
    except AccountingError as exc:
        flash(str(exc), "warning")
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        rows = [(p.sku, p.name, p.category or "", format_qty(p.quantity), p.unit, p.average_cost, p.stock_value,
                 p.sale_price, "Sim" if p.is_low else "") for p in products]
        rows.append(("", "TOTAL", "", "", "", "", total, "", ""))
        return table_response(fmt, "stock", "Relatório de stock",
                              ["SKU", "Produto", "Categoria", "Qtd.", "Un.", "Custo médio", "Valor", "Preço venda",
                               "Stock baixo"], rows)
    start = parse_date(request.args.get("start"), today().replace(day=1))
    end = parse_date(request.args.get("end"), today())
    cogs = -sum((m.value for m in scoped(StockMovement).join(StockMovement.entry, isouter=True).filter(
        StockMovement.date >= start, StockMovement.date <= end,
        StockMovement.kind.in_(("sale", "return", "reversal")), StockMovement.source_type == "invoice")), ZERO)
    recent = scoped(StockMovement).order_by(StockMovement.id.desc()).limit(10).all()
    return render_template("stock/index.html", products=products, total=total, low=low, ledger=ledger, cogs=cogs,
                           start=start, end=end, recent=recent)


@bp.get("/produtos/<int:obj_id>")
@permission_required("stock.view")
def product_detail(obj_id):
    product = get_scoped_or_404(Product, obj_id)
    page = (scoped(StockMovement).filter_by(product_id=product.id).order_by(StockMovement.id.desc())
            .paginate(page=request.args.get("page", 1, type=int), per_page=25, error_out=False))
    return render_template("stock/product.html", p=product, page=page, today=today(),
                           has_movements=product.movements.count() > 0)


@bp.post("/produtos/<int:obj_id>/ajustar")
@permission_required("stock.manage")
def adjust(obj_id):
    product = get_scoped_or_404(Product, obj_id)
    f = request.form
    try:
        movement = svc.adjust(g.company, current_user, product.id, parse_date(f.get("date"), today()),
                              f.get("kind", ""), f.get("quantity", ""), f.get("unit_cost"), f.get("notes"))
        db.session.commit()
        flash("Movimento registado." if movement else "A contagem coincide com o stock; nada a acertar.", "success")
    except AccountingError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
    return redirect(url_for("stock.product_detail", obj_id=obj_id))


@bp.get("/movimentos")
@permission_required("stock.view")
def movements():
    kind = request.args.get("tipo", "")
    q = request.args.get("q", "").strip()
    start, end = parse_date(request.args.get("start")), parse_date(request.args.get("end"))
    query = scoped(StockMovement).join(Product)
    if kind in MOVEMENT_KINDS:
        query = query.filter(StockMovement.kind == kind)
    if q:
        query = query.filter(or_(Product.name.ilike(f"%{q}%"), Product.sku.ilike(f"%{q}%"), Product.barcode == q))
    if start:
        query = query.filter(StockMovement.date >= start)
    if end:
        query = query.filter(StockMovement.date <= end)
    query = query.order_by(StockMovement.id.desc())
    fmt = request.args.get("export")
    if fmt in ("csv", "xlsx", "pdf"):
        return table_response(fmt, "movimentos-stock", "Movimentos de stock",
                              ["Data", "SKU", "Produto", "Tipo", "Quantidade", "Valor", "Saldo", "Utilizador"],
                              [(m.date.strftime("%d/%m/%Y"), m.product.sku, m.product.name, m.kind_label,
                                format_qty(m.quantity), m.value, format_qty(m.balance_quantity), m.created_by.name)
                               for m in query.all()])
    page = query.paginate(page=request.args.get("page", 1, type=int), per_page=30, error_out=False)
    return render_template("stock/movements.html", page=page, kind=kind, q=q, start=start, end=end,
                           kinds=MOVEMENT_KINDS)


@bp.route("/inventario", methods=["GET", "POST"])
@permission_required("stock.manage")
def inventory():
    products = scoped(Product).filter(Product.is_active.is_(True)).order_by(Product.name).all()
    if request.method == "POST":
        date = parse_date(request.form.get("date"), today())
        changed = 0
        try:
            for product in products:
                counted = request.form.get(f"count_{product.id}", "").strip()
                if counted and svc.adjust(g.company, current_user, product.id, date, "count", counted,
                                          notes=request.form.get("notes") or "Contagem física"):
                    changed += 1
            db.session.commit()
            flash(f"Inventário registado: {changed} produto(s) acertado(s).", "success")
            return redirect(url_for("stock.index"))
        except AccountingError as exc:
            db.session.rollback()
            flash(str(exc), "danger")
    return render_template("stock/inventory.html", products=products, today=today())


@bp.route("/compras/nova", methods=["GET", "POST"])
@bp.route("/compras/<int:expense_id>/editar", methods=["GET", "POST"])
@permission_required("finance.manage")
def purchase_form(expense_id=None):
    expense = get_scoped_or_404(Expense, expense_id) if expense_id else None
    if expense and expense.status not in ("draft", "rejected"):
        flash("Só é possível editar compras em rascunho ou rejeitadas.", "warning")
        return redirect(url_for("finance.expense_detail", expense_id=expense.id))
    f = request.form
    if request.method == "POST":
        try:
            date, due = parse_date(f.get("date")), parse_date(f.get("due_date"))
            supplier_id = f.get("supplier_id", type=int)
            if not date or not due:
                raise AccountingError("Datas inválidas.")
            if not supplier_id:
                raise AccountingError("Seleccione o fornecedor.")
            lines = svc.parse_purchase_lines(g.company, f)
            header = {"supplier_id": supplier_id, "supplier_doc": f.get("supplier_doc"), "date": date,
                      "due_date": due, "tax_amount": f.get("tax_amount") or 0, "cost_center_id": None,
                      "description": (f.get("description") or "").strip() or "Compra de mercadorias"}
            expense = svc.save_purchase(g.company, current_user, expense, header, lines)
            if f.get("action") == "submit":
                fin.submit_expense(expense, current_user)
            db.session.commit()
            flash(f"Compra {expense.number} gravada ({expense.status_label}). O stock entra após a aprovação.",
                  "success")
            return redirect(url_for("finance.expense_detail", expense_id=expense.id))
        except (AccountingError, ValueError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            expense = get_scoped_or_404(Expense, expense_id) if expense_id else None
    if request.method == "POST":
        lines = [{"product": p, "quantity": q, "cost": c} for p, q, c in
                 zip(f.getlist("item_product"), f.getlist("item_quantity"), f.getlist("item_cost"))]
    else:
        lines = [{"product": str(i.product_id), "quantity": format_qty(i.quantity),
                  "cost": f"{i.unit_cost:.2f}".replace(".", ",")} for i in expense.items] if expense else []
    products = scoped(Product).filter(Product.is_active.is_(True)).order_by(Product.name).all()
    return render_template("stock/purchase_form.html", expense=expense, lines=lines, products=products,
                           suppliers=choices.suppliers(optional=False), today=today(),
                           default_due=today() + dt.timedelta(days=30)), 422 if request.method == "POST" else 200
