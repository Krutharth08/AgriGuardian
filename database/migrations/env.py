from logging.config import fileConfig
import os

from alembic import context
from sqlalchemy import create_engine, pool

from database.base import Base
from database.session import build_database_url, uses_transaction_pooler
from database.models import Farm, Field, CropCycle, User, CropCatalog, AnalysisFeedback, FarmAction, ModelRegistryEntry, AuditLog, UserNotification, FarmOutcome, BackgroundJob


# Alembic Config object
config = context.config


# Configure Python logging
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


# Metadata used by Alembic autogenerate
target_metadata = Base.metadata


def get_database_url():
    """DATABASE_URL when set, otherwise the POSTGRES_* settings (database/session.py)."""
    return build_database_url()


# Supabase exposes the public schema through its Data API to anyone holding the public anon key.
# After every migration run, tables and sequences owned by the migrating role get row level
# security (with no policies) and lose all privileges for the anon and authenticated API roles.
# The API connects as the owner, which bypasses RLS. The block is a no-op on databases without an
# "anon" role (local PostgreSQL). Set AGRIGUARDIAN_DB_LOCKDOWN=0 to skip it.
LOCKDOWN_SQL = """
DO $agriguardian_lockdown$
DECLARE r record;
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon')
     AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    FOR r IN
      SELECT c.oid::regclass AS rel, c.relkind
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
        AND c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
    LOOP
      IF r.relkind IN ('r', 'p') THEN
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', r.rel);
      END IF;
      IF r.relkind = 'S' THEN
        EXECUTE format('REVOKE ALL ON SEQUENCE %s FROM anon, authenticated', r.rel);
      ELSE
        EXECUTE format('REVOKE ALL ON TABLE %s FROM anon, authenticated', r.rel);
      END IF;
    END LOOP;
  END IF;
END
$agriguardian_lockdown$;
"""


def lockdown_enabled() -> bool:
    return os.getenv("AGRIGUARDIAN_DB_LOCKDOWN", "1").strip().lower() not in ("0", "false", "no")


def include_object(
    object,
    name,
    type_,
    reflected,
    compare_to,
):
    """
    Prevent Alembic from trying to remove database tables
    that are not part of the AgriGuardian SQLAlchemy models.

    This protects PostGIS system tables such as spatial_ref_sys.
    """

    if (
        type_ == "table"
        and reflected
        and compare_to is None
    ):
        return False

    return True


def run_migrations_offline() -> None:
    """
    Run migrations in offline mode.
    """

    url = get_database_url()

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={
            "paramstyle": "named",
        },
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()
        if lockdown_enabled():
            context.execute(LOCKDOWN_SQL)


def run_migrations_online() -> None:
    """
    Run migrations using a live PostgreSQL connection.
    """

    database_url = get_database_url()

    connect_args = {"prepare_threshold": None} if uses_transaction_pooler(database_url) else {}
    connectable = create_engine(
        database_url,
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()
            if lockdown_enabled():
                context.execute(LOCKDOWN_SQL)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
