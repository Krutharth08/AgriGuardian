"""Q8: GET /treatments/lookup must not reload the review overlay or re-parse the KB files on every request.

- refresh_kb() runs one aggregate query (row count + newest created_at of treatment_reviews) and reloads the
  decision rows only when that changed; a new review is applied on the next request.
- Any database error still clears the overlay (fail closed to the file statuses, all unverified).
- The KB JSON files and schema.json are parsed once per process (until a file changes).

Unit tests always run; the database tests follow the usual AGRIGUARDIAN_DB_TESTS=1 / POSTGRES_DB *test* rule.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest import mock
from uuid import uuid4

from backend.app.services import treatment_kb, treatment_reviews
from backend.app.services.treatment_kb import TreatmentKB, entry_content_sha256, kb
from backend.app.services.treatment_reviews import refresh_kb

ROOT = Path(__file__).resolve().parents[1]
DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")

if DB_TESTS_ENABLED:
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import delete

    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.main import app
    from database.models import Analysis, AuditLog, TreatmentReview, User
    from database.session import SessionLocal, engine


def pending_chemical():
    return next(e for e in kb.file_entries().values() if e.data["type"] == "chemical" and e.data["review"]["status"] == "pending_review")


def verified_record(entry) -> dict:
    return {"entry_sha256": entry_content_sha256(entry.data), "decision": "verified", "approved_for_drone": False,
            "drone_approval": None, "reviewed_by": "Dr. Test (MSc Agri, KVK Test)", "reviewed_on": "2026-12-09",
            "notes": "Checked against the current CIB&RC label."}


class FakeDb:
    """Answers the version query with `version` and counts how often the review rows are loaded."""

    def __init__(self, version=(0, None)):
        self.version = version

    def execute(self, _statement):
        return mock.Mock(one=mock.Mock(return_value=self.version))


class RefreshKbUnitTests(unittest.TestCase):
    def setUp(self):
        kb.set_reviews({})
        self.addCleanup(kb.set_reviews, {})
        self.entry = pending_chemical()

    def test_unchanged_version_skips_reloading_reviews(self):
        db = FakeDb((1, "2026-12-09T10:00:00+00:00"))
        with mock.patch.object(treatment_reviews, "latest_reviews", return_value={self.entry.product_key: verified_record(self.entry)}) as load:
            for _ in range(5):
                refresh_kb(db)
        self.assertEqual(load.call_count, 1)
        self.assertIsNotNone(kb.get(self.entry.product_key))

    def test_changed_version_reloads_so_new_review_shows_on_next_request(self):
        db = FakeDb((0, None))
        with mock.patch.object(treatment_reviews, "latest_reviews", return_value={}) as load:
            refresh_kb(db)
        self.assertIsNone(kb.get(self.entry.product_key))
        db.version = (1, "2026-12-09T10:00:00+00:00")
        with mock.patch.object(treatment_reviews, "latest_reviews", return_value={self.entry.product_key: verified_record(self.entry)}) as load:
            refresh_kb(db)
        load.assert_called_once()
        self.assertIsNotNone(kb.get(self.entry.product_key))

    def test_effective_entries_are_reused_while_version_is_unchanged(self):
        db = FakeDb((1, "2026-12-09T10:00:00+00:00"))
        with mock.patch.object(treatment_reviews, "latest_reviews", return_value={self.entry.product_key: verified_record(self.entry)}):
            refresh_kb(db)
            first = kb.entries()
            refresh_kb(db)
            self.assertIs(kb.entries(), first)  # no re-merge / re-hash of every entry per request

    def test_database_error_still_clears_overlay(self):
        db = FakeDb((1, "2026-12-09T10:00:00+00:00"))
        with mock.patch.object(treatment_reviews, "latest_reviews", return_value={self.entry.product_key: verified_record(self.entry)}):
            refresh_kb(db)
        self.assertIsNotNone(kb.get(self.entry.product_key))
        # The version query itself fails.
        broken = mock.Mock()
        broken.execute.side_effect = RuntimeError("database down")
        refresh_kb(broken)
        self.assertIsNone(kb.get(self.entry.product_key))
        self.assertIsNone(kb.reviews_version)
        # After the outage the same version must load the rows again (the cleared overlay is not "current").
        with mock.patch.object(treatment_reviews, "latest_reviews", return_value={self.entry.product_key: verified_record(self.entry)}) as load:
            refresh_kb(db)
        load.assert_called_once()
        self.assertIsNotNone(kb.get(self.entry.product_key))
        # The version query works but loading the rows fails.
        db.version = (2, "2026-12-09T11:00:00+00:00")
        with mock.patch.object(treatment_reviews, "latest_reviews", side_effect=RuntimeError("database down")):
            refresh_kb(db)
        self.assertIsNone(kb.get(self.entry.product_key))

    def test_overlay_set_without_version_is_reloaded(self):
        db = FakeDb((1, "2026-12-09T10:00:00+00:00"))
        with mock.patch.object(treatment_reviews, "latest_reviews", return_value={}):
            refresh_kb(db)
        kb.set_reviews({self.entry.product_key: verified_record(self.entry)})  # e.g. a test or the queue view
        with mock.patch.object(treatment_reviews, "latest_reviews", return_value={}) as load:
            refresh_kb(db)
        load.assert_called_once()
        self.assertIsNone(kb.get(self.entry.product_key))


class KbParsedOncePerProcessTests(unittest.TestCase):
    def test_files_and_schema_are_parsed_once(self):
        fresh = TreatmentKB(kb.directory)
        with mock.patch.object(treatment_kb.json, "loads", wraps=treatment_kb.json.loads) as loads, \
             mock.patch.object(treatment_kb, "_load_schema", wraps=treatment_kb._load_schema) as schema:
            for _ in range(10):
                fresh.entries()
                fresh.file_entries()
                fresh.sourced_for(None, "Turcicum Leaf Blight")
                fresh.version
                fresh.schema()
        self.assertEqual(schema.call_count, 1)
        files = [p for p in kb.directory.glob("*.json") if p.name != "schema.json"]
        self.assertEqual(loads.call_count, 1 + len(files))  # schema.json + each KB file, once
        self.assertGreater(len(fresh.file_entries()), 0)

    def test_build_review_uses_cached_schema(self):
        entry = pending_chemical()
        kb.file_entries()
        with mock.patch.object(treatment_kb, "_load_schema") as schema:
            treatment_reviews.build_review(entry, decision="verified", approved_for_drone=False, drone_approval=None,
                                           reviewer_name="Dr. A. Reviewer", credentials="MSc Agri, KVK Test",
                                           notes="Checked against the current CIB&RC label.")
        schema.assert_not_called()


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class RefreshKbDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.client = TestClient(app)

    def setUp(self):
        now = datetime.now(timezone.utc)
        self.farmer, self.reviewer = uuid4(), uuid4()
        with SessionLocal() as db:
            db.execute(delete(TreatmentReview))
            for uid, role in ((self.farmer, "farmer"), (self.reviewer, "agronomist")):
                db.add(User(id=uid, email=f"{uid}@example.test", name=f"Perf {role}", role=role, language="en", created_at=now, updated_at=now))
            db.commit()
        kb.set_reviews({})
        self.entry = pending_chemical()
        principal = AuthenticatedUser(self.farmer, f"{self.farmer}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal

    def tearDown(self):
        app.dependency_overrides.pop(get_current_user, None)
        with SessionLocal() as db:
            db.execute(delete(TreatmentReview))
            db.execute(delete(AuditLog).where(AuditLog.actor_id == self.farmer))
            db.execute(delete(Analysis).where(Analysis.owner_id == self.farmer))
            db.execute(delete(User).where(User.id.in_([self.farmer, self.reviewer])))
            db.commit()
        kb.set_reviews({})

    def add_review(self, decision="verified", seconds_ago=0):
        created = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
        with SessionLocal() as db:
            db.add(TreatmentReview(entry_id=self.entry.product_key, entry_sha256=entry_content_sha256(self.entry.data),
                                   decision=decision, approved_for_drone=False, reviewer_id=self.reviewer,
                                   reviewer_name="Perf agronomist", reviewer_credentials="MSc Agri, KVK Test",
                                   notes="Checked against the current CIB&RC label.", created_at=created))
            db.commit()

    def test_version_check_and_reload_against_postgres(self):
        with SessionLocal() as db:
            self.assertEqual(treatment_reviews.reviews_version(db), (0, None))
            refresh_kb(db)
            self.assertIsNone(kb.get(self.entry.product_key))
        self.add_review("verified", seconds_ago=60)
        with SessionLocal() as db:  # written elsewhere (another instance): seen on the next request
            refresh_kb(db)
            self.assertIsNotNone(kb.get(self.entry.product_key))
            with mock.patch.object(treatment_reviews, "latest_reviews", wraps=treatment_reviews.latest_reviews) as load:
                refresh_kb(db)
                refresh_kb(db)
            load.assert_not_called()
        self.add_review("retired")
        with SessionLocal() as db:
            refresh_kb(db)
            self.assertIsNone(kb.get(self.entry.product_key))
            self.assertEqual(kb.entries()[self.entry.product_key].data["review"]["status"], "retired")

    def test_lookup_shows_new_review_on_next_request_and_skips_reload(self):
        now = datetime.now(timezone.utc)
        with SessionLocal() as db:
            analysis = Analysis(owner_id=self.farmer, analysis_type="image", crop_name=self.entry.crop,
                                disease_name=self.entry.data["target_condition"], confidence=0.9, status="completed",
                                health_status="unhealthy", abstained=False, created_at=now, updated_at=now)
            db.add(analysis)
            db.commit()
            analysis_id = analysis.id

        def statuses():
            response = self.client.get(f"/api/v1/treatments/lookup?analysis_id={analysis_id}")
            self.assertEqual(response.status_code, 200, response.text)
            return {item["product_key"]: item["review_status"] for item in response.json()["chemical"]}

        self.assertEqual(statuses().get(self.entry.product_key), "pending_review")
        self.add_review("verified")
        self.assertEqual(statuses().get(self.entry.product_key), "verified")
        with mock.patch.object(treatment_reviews, "latest_reviews", wraps=treatment_reviews.latest_reviews) as load:
            self.assertEqual(statuses().get(self.entry.product_key), "verified")
        load.assert_not_called()

    def test_reviews_version_is_one_statement(self):
        from sqlalchemy import event

        seen = []
        listener = lambda *args: seen.append(args[2])  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        try:
            with SessionLocal() as db:
                refresh_kb(db)
                seen.clear()
                refresh_kb(db)
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        self.assertEqual(len(seen), 1)
        self.assertIn("count", seen[0].lower())


if __name__ == "__main__":
    unittest.main()
