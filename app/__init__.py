"""FINANCE PRO — fábrica da aplicação Flask."""
import os

from flask import Flask, g, jsonify, render_template, request, session, url_for
from flask_login import current_user
from sqlalchemy import text
from werkzeug.middleware.proxy_fix import ProxyFix

from app.extensions import csrf, db, login_manager, migrate


def create_app(config_name: str | None = None) -> Flask:
    from config import CONFIGS

    config_name = config_name or os.environ.get("FLASK_ENV_NAME") or (
        "production" if os.environ.get("RENDER") or os.environ.get("VERCEL") else "development")
    config_cls = CONFIGS[config_name]
    if hasattr(config_cls, "validate"):
        config_cls.validate()

    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_cls)
    try:
        os.makedirs(app.instance_path, exist_ok=True)
    except OSError:  # disco só de leitura (Vercel)
        pass
    if os.environ.get("RENDER") or os.environ.get("VERCEL"):
        # atrás de um proxy: IP real do cliente (limitação de tentativas) e esquema https
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    db.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    login_manager.init_app(app)

    from app import models  # noqa: F401  (registar modelos)

    @login_manager.user_loader
    def load_user(user_id):
        user = db.session.get(models.User, int(user_id))
        return user if user and user.is_active else None

    _register_blueprints(app)
    _register_hooks(app)
    _register_template_helpers(app)
    _register_errors(app)
    _register_cli(app)
    return app


def _register_blueprints(app):
    from app.api.routes import bp as api_bp
    from app.routes.accounting import bp as accounting_bp
    from app.routes.admin import bp as admin_bp
    from app.routes.assets import bp as assets_bp
    from app.routes.assistant import bp as assistant_bp
    from app.routes.audit import bp as audit_bp
    from app.routes.auth import bp as auth_bp
    from app.routes.budget import bp as budget_bp
    from app.routes.commitments import bp as commitments_bp
    from app.routes.cron import bp as cron_bp
    from app.routes.dashboard import bp as dashboard_bp
    from app.routes.documents import bp as documents_bp
    from app.routes.finance import bp as finance_bp
    from app.routes.payroll import bp as payroll_bp
    from app.routes.reports import bp as reports_bp
    from app.routes.risks import bp as risks_bp
    from app.routes.settings import bp as settings_bp
    from app.routes.stock import bp as stock_bp
    from app.routes.tax import bp as tax_bp
    from app.routes.treasury import bp as treasury_bp

    for bp in (auth_bp, dashboard_bp, accounting_bp, admin_bp, risks_bp, api_bp, finance_bp, documents_bp,
               treasury_bp, tax_bp, payroll_bp, assets_bp, budget_bp, audit_bp, reports_bp, settings_bp, stock_bp, assistant_bp, cron_bp, commitments_bp):
        app.register_blueprint(bp)

    @app.get("/health")
    def health():
        try:
            db.session.execute(text("SELECT 1"))
            return jsonify(status="ok", database="ok")
        except Exception:  # pragma: no cover
            return jsonify(status="error", database="unavailable"), 503


CSP = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net https://unpkg.com https://cdnjs.cloudflare.com; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net; "
    "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)


def _register_hooks(app):
    from app.utils.security import resolve_current_company

    @app.before_request
    def before():
        session.permanent = True  # expira após PERMANENT_SESSION_LIFETIME de inactividade
        resolve_current_company()

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("Content-Security-Policy", CSP)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if not app.debug and not app.testing:
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if current_user.is_authenticated:
            resp.headers["Cache-Control"] = "no-store"
        return resp


def _register_template_helpers(app):
    from app.utils.money import format_money

    @app.template_filter("money")
    def money_filter(value, currency=None, show_currency=True):
        if currency is None:
            company = g.get("company")
            currency = company.currency if company else "MZN"
        return format_money(value, currency, show_currency)

    @app.template_filter("date_pt")
    def date_pt(value):
        return value.strftime("%d/%m/%Y") if value else "—"

    @app.template_filter("datetime_pt")
    def datetime_pt(value):
        if not value:
            return "—"
        from datetime import timezone
        from zoneinfo import ZoneInfo
        try:
            tz = ZoneInfo(app.config["TIMEZONE"])
        except Exception:  # tzdata ausente
            return value.strftime("%d/%m/%Y %H:%M") + " UTC"
        return value.replace(tzinfo=timezone.utc).astimezone(tz).strftime("%d/%m/%Y %H:%M")

    @app.context_processor
    def inject():
        unread = 0
        companies = []
        if current_user.is_authenticated:
            from app.models import Company, Notification
            unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
            if current_user.is_superadmin:
                companies = Company.query.filter_by(is_active=True).order_by(Company.name).all()
        company = g.get("company")
        logo = url_for("documents.file", doc_id=company.logo_document_id) if company and company.logo_document_id else None
        return {"current_company": company, "unread_notifications": unread,
                "switchable_companies": companies, "company_logo": logo}


def _register_errors(app):
    def render_error(code, title, message):
        if request.path.startswith("/api/"):
            return jsonify(error=title, message=message), code
        return render_template("errors/error.html", code=code, title=title, message=message), code

    @app.errorhandler(403)
    def forbidden(e):
        return render_error(403, "Acesso negado", "Não tem permissão para aceder a este recurso.")

    @app.errorhandler(404)
    def not_found(e):
        return render_error(404, "Página não encontrada", "O registo ou a página pedida não existe.")

    @app.errorhandler(409)
    def conflict(e):
        return render_error(409, "Sem empresa activa", getattr(e, "description", "") or "")

    @app.errorhandler(413)
    def too_large(e):
        return render_error(413, "Ficheiro demasiado grande", f"O limite é de {app.config['MAX_CONTENT_LENGTH'] // (1024 * 1024) - 1} MB.")

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        return render_error(500, "Erro interno", "Ocorreu um erro inesperado. A operação não foi gravada.")

    from flask_wtf.csrf import CSRFError

    @app.errorhandler(CSRFError)
    def csrf_error(e):
        return render_error(400, "Sessão expirada", "O formulário expirou. Recarregue a página e tente novamente.")


def _register_cli(app):
    import click

    from app.models import Company, Role, User
    from app.services.auth_service import password_problems
    from app.services.permissions import sync_roles

    @app.cli.command("init-roles")
    @click.option("--reset", is_flag=True, help="Repor as permissões por omissão dos perfis de sistema.")
    def init_roles(reset):
        """Cria/actualiza permissões e perfis de sistema."""
        sync_roles(reset=reset)
        click.echo("Perfis e permissões sincronizados.")

    @app.cli.command("create-admin")
    @click.option("--email", envvar="ADMIN_EMAIL", prompt="Email do administrador")
    @click.option("--name", envvar="ADMIN_NAME", default="Administrador")
    @click.option("--password", envvar="ADMIN_PASSWORD", prompt=True, hide_input=True, confirmation_prompt=True)
    def create_admin(email, name, password):
        """Cria o Super Administrador inicial."""
        problems = password_problems(password)
        if problems:
            raise click.ClickException("Palavra-passe fraca: " + ", ".join(problems))
        sync_roles()
        email = email.strip().lower()
        if User.query.filter_by(email=email).first():
            raise click.ClickException("Já existe um utilizador com esse email.")
        user = User(name=name, email=email)
        user.set_password(password)
        user.roles = [Role.query.filter_by(code="superadmin").one()]
        db.session.add(user)
        db.session.commit()
        click.echo(f"Super Administrador {email} criado. Active a autenticação de dois factores no primeiro acesso.")

    @app.cli.command("run-checks")
    def run_checks_cmd():
        """Detecção de irregularidades e alertas para todas as empresas activas (agendar diariamente)."""
        from app.services.alerts import run_all_checks
        for company in Company.query.filter_by(is_active=True).all():
            new, detected, sent, _ = run_all_checks(company)
            db.session.commit()
            click.echo(f"{company.name}: {new} novo(s) indício(s) de {detected}; {sent} notificação(ões).")

    @app.cli.command("sync-chart")
    def sync_chart_cmd():
        """Acrescenta às empresas as contas base em falta (ex.: após actualizar o sistema)."""
        from app.services.chart_of_accounts import install_chart
        for company in Company.query.all():
            install_chart(company.id)
        db.session.commit()
        click.echo("Planos de contas sincronizados.")

    @app.cli.command("setup-db")
    def setup_db():
        """Migrações, perfis e contas base (necessário antes da 1.ª utilização e após actualizações)."""
        from flask_migrate import upgrade

        from app.services.chart_of_accounts import install_chart
        upgrade()
        sync_roles()
        for company in Company.query.all():
            install_chart(company.id)
        db.session.commit()
        click.echo("Base de dados preparada.")

    @app.cli.command("seed-demo")
    def seed_demo_cmd():
        """Cria a empresa e os dados DEMONSTRATIVOS (fictícios)."""
        from app.services.seed import seed_demo
        password = seed_demo()
        if password:
            click.echo("Dados demonstrativos criados. Utilizadores demo (palavra-passe comum):")
            click.echo(f"  palavra-passe: {password}")
            for u in User.query.join(Company).filter(Company.is_demo.is_(True)).all():
                click.echo(f"  {u.email:35} {u.role_names}")
        else:
            click.echo("A empresa demonstrativa já existe; nada a fazer.")
