"""Migration safety checks.

The static checks always run. The round-trip check needs a dedicated,
disposable database and only runs when AGRIGUARDIAN_MIGRATION_TEST_DB names a
database containing "test" (it downgrades to base, which empties that DB).
"""
import ast
import os
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = ROOT / "database/migrations/versions"


def _function(tree: ast.Module, name: str) -> ast.FunctionDef:
    return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)


class MigrationStaticTests(unittest.TestCase):
    def setUp(self):
        self.migrations = {path.name: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(VERSIONS.glob("*.py"))}

    def _assignments(self, tree):
        values = {}
        for node in tree.body:
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target if isinstance(node, ast.AnnAssign) else None
            if isinstance(target, ast.Name) and target.id in {"revision", "down_revision"} and node.value is not None:
                values[target.id] = ast.literal_eval(node.value)
        return values

    def test_revision_chain_is_linear_with_one_head(self):
        revisions = {name: self._assignments(tree) for name, tree in self.migrations.items()}
        ids = {values["revision"] for values in revisions.values()}
        parents = [values["down_revision"] for values in revisions.values()]
        self.assertEqual(parents.count(None), 1, "expected exactly one base migration")
        self.assertEqual(len(parents), len(set(parents)), "two migrations share a parent (branch)")
        heads = ids - {parent for parent in parents if parent}
        self.assertEqual(len(heads), 1, f"expected one head, found {heads}")

    def test_every_migration_has_a_real_downgrade(self):
        for name, tree in self.migrations.items():
            with self.subTest(migration=name):
                body = _function(tree, "downgrade").body
                self.assertFalse(len(body) == 1 and isinstance(body[0], ast.Pass), "downgrade is a no-op")

    def test_upgrades_never_drop_or_delete_existing_data(self):
        for name, tree in self.migrations.items():
            violations = []
            for node in ast.walk(_function(tree, "upgrade")):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"drop_table", "drop_column"}:
                    violations.append(f"line {node.lineno}: op.{node.func.attr}")
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if node.value.strip().upper().startswith(("DELETE", "TRUNCATE", "DROP TABLE")):
                        violations.append(f"line {node.lineno}: {node.value[:60]}")
            with self.subTest(migration=name):
                self.assertEqual(violations, [])

    def test_postgis_extension_is_enabled_before_geometry_columns(self):
        source = (VERSIONS / "c7a61f39d204_add_field_boundary_postgis.py").read_text(encoding="utf-8")
        self.assertLess(source.index("CREATE EXTENSION IF NOT EXISTS postgis"), source.index('op.add_column("fields"'))


@unittest.skipUnless("test" in os.getenv("AGRIGUARDIAN_MIGRATION_TEST_DB", ""), "Set AGRIGUARDIAN_MIGRATION_TEST_DB to a disposable database name containing 'test'.")
class MigrationRoundTripTests(unittest.TestCase):
    def test_upgrade_downgrade_upgrade_on_empty_database(self):
        from unittest.mock import patch

        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine, inspect
        from sqlalchemy.engine import URL

        from database.config import settings

        database = os.environ["AGRIGUARDIAN_MIGRATION_TEST_DB"]
        config = Config(str(ROOT / "alembic.ini"))
        with patch.object(settings, "postgres_db", database):
            command.upgrade(config, "head")
            command.downgrade(config, "base")
            command.upgrade(config, "head")
        engine = create_engine(URL.create(
            "postgresql+psycopg", username=settings.postgres_user, password=settings.postgres_password,
            host=settings.postgres_host, port=settings.postgres_port, database=database,
        ))
        try:
            inspector = inspect(engine)
            tables = set(inspector.get_table_names())
            for table in ("users", "farms", "fields", "crop_cycles", "analyses", "background_jobs", "farm_actions", "farm_outcomes"):
                self.assertIn(table, tables)
            self.assertIn("archived_at", {column["name"] for column in inspector.get_columns("fields")})
        finally:
            engine.dispose()
