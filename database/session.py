import os

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import sessionmaker

from database.config import settings


def build_database_url() -> URL:
    """DATABASE_URL when set (cloud), otherwise the POSTGRES_* parts from .env (local, unchanged).

    URL.create() / make_url() keep special characters in the password from breaking the URL.
    """
    if settings.database_url:
        url = make_url(settings.database_url.strip())
        if url.drivername in ("postgres", "postgresql", "postgresql+psycopg2"):
            url = url.set(drivername="postgresql+psycopg")
        return url
    return URL.create(
        drivername="postgresql+psycopg",
        username=settings.postgres_user,
        password=settings.postgres_password,
        host=settings.postgres_host,
        port=settings.postgres_port,
        database=settings.postgres_db,
    )


def uses_transaction_pooler(url: URL) -> bool:
    """PgBouncer in transaction mode cannot keep prepared statements: Supabase's shared pooler (port 6543)
    and Neon's pooled endpoints (host name contains "-pooler.")."""
    flag = os.getenv("AGRIGUARDIAN_DB_TRANSACTION_POOLER", "").strip().lower()
    if flag in ("1", "true", "yes"):
        return True
    if flag in ("0", "false", "no"):
        return False
    return url.port == 6543 or "-pooler." in (url.host or "")


def engine_options(url: URL) -> dict:
    options: dict = {"pool_pre_ping": True}
    if uses_transaction_pooler(url):
        # psycopg 3 prepares a statement after 5 executions by default; None turns that off.
        options["connect_args"] = {"prepare_threshold": None}
    if os.getenv("AGRIGUARDIAN_RUNTIME", "local").strip().lower() == "vercel":
        # A warm serverless instance reuses one connection instead of opening (TCP + TLS + auth) a new one per
        # request. Kept small because the instance is frozen between requests and many instances can run at
        # once; pre_ping replaces a connection the server closed while frozen, and recycle keeps none past 5 min.
        options.update(pool_size=1, max_overflow=2, pool_recycle=300, pool_timeout=10)
    return options


database_url = build_database_url()

engine = create_engine(
    database_url,
    **engine_options(database_url),
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)
