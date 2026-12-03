"""Configuração da aplicação FINANCE PRO.

Todas as credenciais vêm de variáveis de ambiente. Nunca colocar segredos neste ficheiro.
"""
import hashlib
import hmac
import os
from datetime import timedelta

from dotenv import load_dotenv
from sqlalchemy.pool import NullPool

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

# Na Vercel cada pedido corre numa função sem disco persistente.
SERVERLESS = bool(os.environ.get("VERCEL"))


def _normalise_db_url(url: str | None) -> str | None:
    """Neon/Render fornecem 'postgres://' ou 'postgresql://'; o SQLAlchemy usa o driver psycopg 3."""
    if not url:
        return None
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _secret_key() -> str | None:
    """SECRET_KEY do ambiente ou, na sua falta, uma chave derivada de DATABASE_URL (que já é secreta).

    A chave derivada é igual em todos os processos e muda quando a palavra-passe da base de dados muda.
    """
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    url = os.environ.get("DATABASE_URL")
    return hmac.new(url.encode(), b"financepro-secret-key", hashlib.sha256).hexdigest() if url else None


class Config:
    SECRET_KEY = _secret_key()
    SQLALCHEMY_DATABASE_URI = _normalise_db_url(os.environ.get("DATABASE_URL")) or (
        "sqlite:///" + os.path.join(BASE_DIR, "instance", "financepro-dev.db")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Em serverless não se guardam ligações entre pedidos (use a ligação «pooled» da Neon).
    SQLALCHEMY_ENGINE_OPTIONS = ({"poolclass": NullPool} if SERVERLESS
                                 else {"pool_pre_ping": True, "pool_recycle": 280})

    # Sessões e cookies
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=int(os.environ.get("SESSION_MINUTES", "30")))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "1") == "1"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_DURATION = timedelta(days=1)

    WTF_CSRF_TIME_LIMIT = 3600

    # Limitação de tentativas de login
    LOGIN_MAX_ATTEMPTS = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5"))
    LOGIN_LOCK_MINUTES = int(os.environ.get("LOGIN_LOCK_MINUTES", "15"))

    # Regionalização (Moçambique)
    TIMEZONE = "Africa/Maputo"
    DEFAULT_CURRENCY = "MZN"
    SUPPORTED_CURRENCIES = ["MZN", "USD", "EUR", "ZAR"]

    # A Vercel recusa corpos de pedido acima de 4,5 MB.
    MAX_CONTENT_LENGTH = (4 if SERVERLESS else 11) * 1024 * 1024

    # A ligação «pooled» da Neon (PgBouncer) não combina com instruções preparadas em serverless.
    if SERVERLESS and SQLALCHEMY_DATABASE_URI.startswith("postgresql"):
        SQLALCHEMY_ENGINE_OPTIONS["connect_args"] = {"prepare_threshold": None}

    CRON_SECRET = os.environ.get("CRON_SECRET")

    # Recuperação de palavra-passe por email (opcional)
    SMTP_HOST = os.environ.get("SMTP_HOST")
    SMTP_PORT = int(os.environ.get("SMTP_PORT") or "587")
    SMTP_USER = os.environ.get("SMTP_USER")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD")
    MAIL_FROM = os.environ.get("MAIL_FROM")
    APP_BASE_URL = os.environ.get("APP_BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL")

    # Armazenamento de documentos: S3/R2 em produção (o disco do Render é efémero).
    S3_BUCKET = os.environ.get("S3_BUCKET")
    S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL")  # ex.: https://<conta>.r2.cloudflarestorage.com
    S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID")
    S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY")
    S3_REGION = os.environ.get("S3_REGION", "auto")
    DOCUMENTS_DIR = os.environ.get("DOCUMENTS_DIR")
    ITEMS_PER_PAGE = 20


class DevelopmentConfig(Config):
    DEBUG = True
    ALLOW_LOCAL_DOCUMENTS = True  # só em desenvolvimento: documentos em instance/documents
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False
    SECRET_KEY = os.environ.get("SECRET_KEY") or "dev-only-insecure-key-change-me"


class TestingConfig(Config):
    TESTING = True
    SECRET_KEY = "test-key"
    S3_BUCKET = None
    ALLOW_LOCAL_DOCUMENTS = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    WTF_CSRF_ENABLED = False
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False


class ProductionConfig(Config):
    @classmethod
    def validate(cls):
        if not os.environ.get("DATABASE_URL"):
            raise RuntimeError("Variáveis de ambiente em falta: DATABASE_URL")


CONFIGS = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
