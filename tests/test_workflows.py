"""Workflows: agronomist treatment review, treatment follow-ups, nearby outbreak alerts.

Unit tests always run. API tests run against real PostgreSQL/PostGIS only when AGRIGUARDIAN_DB_TESTS=1 and
POSTGRES_DB contains "test" (same rule as the other database API tests).
"""
from __future__ import annotations

import copy
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from backend.app.services import workflows
from backend.app.services.treatment_kb import KBEntry, TreatmentKB, apply_review, entry_content_sha256, kb
from backend.app.services.treatment_reviews import ReviewError, build_review, refresh_kb

ROOT = Path(__file__).resolve().parents[1]
DB_TESTS_ENABLED = os.getenv("AGRIGUARDIAN_DB_TESTS") == "1" and "test" in os.getenv("POSTGRES_DB", "")

if DB_TESTS_ENABLED:
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import delete, select

    from backend.app.core.auth import AuthenticatedUser, get_current_user
    from backend.app.main import app
    from database.models import Analysis, AnalysisFeedback, AnalysisFollowup, TreatmentReview, User, UserNotification
    from database.session import SessionLocal


DRONE_APPROVAL = {"evidence": "Listed in the CIB&RC interim drone-use approval for this crop/target.",
                  "source_url": "https://ppqs.gov.in/divisions/cib-rc/drone", "publisher_type": "CIB&RC"}


def first_chemical() -> KBEntry:
    return next(e for e in kb.file_entries().values() if e.data["type"] == "chemical" and e.data["review"]["status"] == "pending_review")


def first_non_chemical() -> KBEntry:
    return next(e for e in kb.file_entries().values() if e.data["type"] == "non_chemical")


def review(entry: KBEntry, **overrides) -> dict:
    values = dict(decision="verified", approved_for_drone=False, drone_approval=None, reviewer_name="Dr. A. Reviewer",
                  credentials="MSc Agri (Plant Pathology), KVK Test", notes="Checked against the current CIB&RC label.")
    values.update(overrides)
    return build_review(entry, **values)


class TreatmentReviewUnitTests(unittest.TestCase):
    def tearDown(self):
        kb.set_reviews({})

    def test_content_hash_ignores_review_controlled_keys_only(self):
        entry = first_chemical()
        data = copy.deepcopy(entry.data)
        data["review"]["status"] = "verified"
        data["approved_for_drone"] = True
        self.assertEqual(entry_content_sha256(data), entry_content_sha256(entry.data))
        data["label_dose"]["max"] = data["label_dose"]["max"] + 1
        self.assertNotEqual(entry_content_sha256(data), entry_content_sha256(entry.data))

    def test_verified_review_overlays_and_makes_entry_orderable(self):
        entry = first_chemical()
        self.assertIsNone(kb.get(entry.product_key))
        kb.set_reviews({entry.product_key: review(entry)})
        merged = kb.get(entry.product_key)
        self.assertIsNotNone(merged)
        self.assertTrue(merged.verified)
        self.assertEqual(merged.data["review"]["reviewed_by"], "Dr. A. Reviewer (MSc Agri (Plant Pathology), KVK Test)")
        self.assertFalse(merged.data["approved_for_drone"])
        # The file entry itself is never modified.
        self.assertEqual(kb.file_entries()[entry.product_key].data["review"]["status"], "pending_review")

    def test_review_of_changed_content_does_not_apply(self):
        entry = first_chemical()
        stale = review(entry)
        stale["entry_sha256"] = "0" * 64
        kb.set_reviews({entry.product_key: stale})
        self.assertIsNone(kb.get(entry.product_key))
        self.assertIs(apply_review(entry, stale), entry)

    def test_retired_entry_is_hidden_from_sourced_lookup(self):
        entry = first_chemical()
        condition = entry.data["target_condition"]
        self.assertIn(entry.product_key, [e.product_key for e in kb.sourced_for(entry.crop, condition)])
        kb.set_reviews({entry.product_key: review(entry, decision="retired")})
        self.assertNotIn(entry.product_key, [e.product_key for e in kb.sourced_for(entry.crop, condition)])

    def test_drone_approval_needs_official_evidence_and_verified(self):
        entry = first_chemical()
        with self.assertRaises(ReviewError):
            review(entry, approved_for_drone=True, drone_approval=None)
        with self.assertRaises(ReviewError):
            review(entry, approved_for_drone=True, drone_approval={**DRONE_APPROVAL, "publisher_type": "Retailer"})
        with self.assertRaises(ReviewError):
            review(entry, approved_for_drone=True, drone_approval={**DRONE_APPROVAL, "source_url": "http://insecure"})
        with self.assertRaises(ReviewError):
            review(entry, decision="retired", approved_for_drone=True, drone_approval=DRONE_APPROVAL)
        record = review(entry, approved_for_drone=True, drone_approval=DRONE_APPROVAL)
        kb.set_reviews({entry.product_key: record})
        merged = kb.get(entry.product_key)
        self.assertTrue(merged.data["approved_for_drone"])
        self.assertIn(entry.product_key, [e.product_key for e in kb.verified_products(approved_for_drone=True)])

    def test_non_chemical_cannot_be_drone_approved(self):
        with self.assertRaises(ReviewError):
            review(first_non_chemical(), approved_for_drone=True, drone_approval=DRONE_APPROVAL)

    def test_decision_needs_credentials_and_explanation(self):
        entry = first_chemical()
        with self.assertRaises(ReviewError):
            review(entry, credentials="")
        with self.assertRaises(ReviewError):
            review(entry, notes="ok")
        with self.assertRaises(ReviewError):
            review(entry, reviewer_name=" ")
        with self.assertRaises(ReviewError):
            review(entry, decision="approved")
        self.assertEqual(review(entry, decision="pending_review", notes="")["decision"], "pending_review")

    def test_refresh_fails_closed_to_file_status(self):
        entry = first_chemical()
        kb.set_reviews({entry.product_key: review(entry)})
        broken = MagicMock()
        broken.scalars.side_effect = RuntimeError("database down")
        refresh_kb(broken)
        self.assertIsNone(kb.get(entry.product_key))

    def test_separate_kb_instance_is_independent(self):
        other = TreatmentKB(kb.directory)
        entry = first_chemical()
        kb.set_reviews({entry.product_key: review(entry)})
        self.assertIsNone(other.get(entry.product_key))


class WorkflowUnitTests(unittest.TestCase):
    def analysis(self, **values):
        base = dict(status="completed", abstained=False, disease_name="Turcicum Leaf Blight")
        base.update(values)
        return SimpleNamespace(**base)

    def test_only_named_non_healthy_results_get_followups(self):
        self.assertTrue(workflows.is_diagnosis(self.analysis()))
        self.assertFalse(workflows.is_diagnosis(self.analysis(abstained=True)))
        self.assertFalse(workflows.is_diagnosis(self.analysis(disease_name=None)))
        self.assertFalse(workflows.is_diagnosis(self.analysis(disease_name="Healthy")))
        self.assertFalse(workflows.is_diagnosis(self.analysis(status="failed")))

    def test_distance_and_privacy_band(self):
        self.assertAlmostEqual(workflows.haversine_km(30.0, 75.0, 30.0, 75.0), 0.0)
        self.assertAlmostEqual(workflows.haversine_km(30.0, 75.0, 31.0, 75.0), 111.19, places=1)
        self.assertEqual(workflows.distance_band(0.4), 5)
        self.assertEqual(workflows.distance_band(7.2), 10)
        self.assertEqual(workflows.distance_band(10.0), 10)

    def test_field_point_uses_boundary_centroid_when_no_point(self):
        field = SimpleNamespace(latitude=None, longitude=None, boundary={"type": "Polygon", "coordinates": [[[75.0, 30.0], [75.2, 30.0], [75.2, 30.2], [75.0, 30.2], [75.0, 30.0]]]})
        lat, lon = workflows.field_point(field)
        self.assertAlmostEqual(lat, 30.1)
        self.assertAlmostEqual(lon, 75.1)
        self.assertIsNone(workflows.field_point(SimpleNamespace(latitude=None, longitude=None, boundary=None)))

    def test_complete_followup_requires_known_outcome(self):
        row = SimpleNamespace(owner_id=uuid4(), status="due", outcome=None, followup_analysis_id=None, notes=None, completed_at=None, updated_at=None)
        with self.assertRaises(ValueError):
            workflows.complete_followup(MagicMock(), row, outcome="cured", notes=None, followup_analysis_id=None)
        workflows.complete_followup(MagicMock(), row, outcome="improved", notes="  Spots stopped spreading ", followup_analysis_id=None)
        self.assertEqual((row.status, row.outcome, row.notes), ("done", "improved", "Spots stopped spreading"))


@unittest.skipUnless(DB_TESTS_ENABLED, "Set AGRIGUARDIAN_DB_TESTS=1 and a POSTGRES_DB containing 'test' to run database API tests.")
class WorkflowApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        kb.set_reviews({})

    def setUp(self):
        now = datetime.now(timezone.utc)
        self.farmer, self.neighbour, self.agronomist, self.admin = uuid4(), uuid4(), uuid4(), uuid4()
        with SessionLocal() as db:
            db.execute(delete(TreatmentReview))
            for uid, role in ((self.farmer, "farmer"), (self.neighbour, "farmer"), (self.agronomist, "agronomist"), (self.admin, "admin")):
                db.add(User(id=uid, email=f"{uid}@example.test", name=f"User {role}", role=role, language="en", created_at=now, updated_at=now))
            db.commit()
        self.act_as(self.farmer)
        # Unique per test so results left in the shared test database by earlier runs never count.
        self.condition = f"Test Blight {uuid4().hex[:8]}"

    def tearDown(self):
        with SessionLocal() as db:
            db.execute(delete(TreatmentReview))
            db.commit()
        kb.set_reviews({})

    def act_as(self, user_id):
        principal = AuthenticatedUser(user_id, f"{user_id}@example.test", None, None, None)
        app.dependency_overrides[get_current_user] = lambda: principal

    def field_at(self, lat, lon, name="Plot"):
        farm = self.client.post("/api/v1/farms", json={"name": "Farm", "owner_name": "Owner", "state": "Punjab", "district": "Ludhiana"})
        self.assertEqual(farm.status_code, 201, farm.text)
        field = self.client.post("/api/v1/fields", json={"farm_id": farm.json()["id"], "name": name, "area_hectares": 1.0, "latitude": lat, "longitude": lon})
        self.assertEqual(field.status_code, 201, field.text)
        return field.json()["id"]

    def add_analysis(self, owner, field_id, *, condition=None, confidence=0.95, days_ago=0.0, previous=None, crop="Maize"):
        created = datetime.now(timezone.utc) - timedelta(days=days_ago)
        condition = condition or self.condition
        with SessionLocal() as db:
            row = Analysis(owner_id=owner, field_id=field_id, analysis_type="image", crop_name=crop, disease_name=condition,
                           confidence=confidence, status="completed", health_status="unhealthy", abstained=False,
                           previous_analysis_id=previous, created_at=created, updated_at=created)
            db.add(row)
            db.commit()
            return row.id

    # ---- review queue
    def test_farmer_cannot_review_and_agronomist_can(self):
        entry = first_chemical()
        self.assertEqual(self.client.get("/api/v1/treatment-reviews").status_code, 403)
        self.assertEqual(self.client.post("/api/v1/treatment-reviews", json={"entry_id": entry.product_key, "decision": "verified", "credentials": "MSc", "notes": "x" * 20}).status_code, 403)
        self.act_as(self.agronomist)
        queue = self.client.get("/api/v1/treatment-reviews").json()
        self.assertGreater(queue["summary"]["pending_review"], 0)
        self.assertIn(entry.product_key, [item["entry_id"] for item in queue["items"]])
        response = self.client.post("/api/v1/treatment-reviews", json={"entry_id": entry.product_key, "decision": "verified",
                                                                     "credentials": "MSc Agri, KVK Test", "notes": "Checked current label and source."})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["item"]["status"], "verified")
        self.assertEqual(self.client.get(f"/api/v1/treatment-reviews/history/{entry.product_key}").json()[0]["decision"], "verified")
        with SessionLocal() as db:
            self.assertEqual(db.scalar(select(TreatmentReview.reviewer_id).where(TreatmentReview.entry_id == entry.product_key)), self.agronomist)

    def test_verified_entry_appears_as_verified_in_farmer_lookup(self):
        entry = first_chemical()
        field_id = self.field_at(30.9, 75.85)
        analysis_id = self.add_analysis(self.farmer, field_id, condition=entry.data["target_condition"], crop=entry.crop)
        before = self.client.get(f"/api/v1/treatments/lookup?analysis_id={analysis_id}")
        self.assertEqual(before.status_code, 200, before.text)
        self.assertNotEqual({i["product_key"]: i["review_status"] for i in before.json().get("chemical", [])}.get(entry.product_key), "verified")
        self.act_as(self.agronomist)
        self.client.post("/api/v1/treatment-reviews", json={"entry_id": entry.product_key, "decision": "verified", "credentials": "MSc Agri", "notes": "Checked current label."})
        self.act_as(self.farmer)
        after = self.client.get(f"/api/v1/treatments/lookup?analysis_id={analysis_id}").json()
        statuses = {item["product_key"]: item["review_status"] for item in after.get("chemical", [])}
        self.assertEqual(statuses.get(entry.product_key), "verified")

    def test_invalid_review_is_rejected_with_reason(self):
        self.act_as(self.agronomist)
        entry = first_chemical()
        response = self.client.post("/api/v1/treatment-reviews", json={"entry_id": entry.product_key, "decision": "retired", "credentials": "MSc Agri", "notes": "short"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.post("/api/v1/treatment-reviews", json={"entry_id": "maize.nope.nope", "decision": "verified", "credentials": "MSc Agri", "notes": "Checked current label."}).status_code, 404)

    def test_admin_grants_agronomist_role_by_email(self):
        self.act_as(self.agronomist)
        self.assertEqual(self.client.post("/api/v1/treatment-reviews/reviewers", json={"email": f"{self.farmer}@example.test"}).status_code, 403)
        self.act_as(self.admin)
        response = self.client.post("/api/v1/treatment-reviews/reviewers", json={"email": f"{self.farmer}@EXAMPLE.test"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["role"], "agronomist")
        self.assertEqual(self.client.post("/api/v1/treatment-reviews/reviewers", json={"email": f"{self.farmer}@example.test", "grant": False}).json()["role"], "farmer")

    # ---- follow-ups
    def test_followup_due_after_delay_then_recorded(self):
        field_id = self.field_at(30.9, 75.85)
        old = self.add_analysis(self.farmer, field_id, days_ago=8)
        fresh = self.add_analysis(self.farmer, field_id, days_ago=1)
        self.add_analysis(self.farmer, field_id, condition="Healthy", days_ago=9)
        later = self.add_analysis(self.farmer, field_id, days_ago=0, previous=old)
        data = self.client.get("/api/v1/followups").json()
        due_ids = [item["analysis_id"] for item in data["due"]]
        self.assertIn(str(old), due_ids)
        self.assertIn(str(fresh), [item["analysis_id"] for item in data["upcoming"]])
        item = next(item for item in data["due"] if item["analysis_id"] == str(old))
        self.assertEqual(item["followup_analysis"]["id"], str(later))
        self.act_as(self.neighbour)
        self.assertEqual(self.client.patch(f"/api/v1/followups/{item['id']}", json={"outcome": "improved"}).status_code, 404)
        self.act_as(self.farmer)
        self.assertEqual(self.client.patch(f"/api/v1/followups/{item['id']}", json={"outcome": "cured"}).status_code, 422)
        done = self.client.patch(f"/api/v1/followups/{item['id']}", json={"outcome": "improved", "followup_analysis_id": str(later)})
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(self.client.patch(f"/api/v1/followups/{item['id']}", json={"outcome": "worse"}).status_code, 409)
        with SessionLocal() as db:
            n = workflows.notify_due_followups(db)
            db.commit()
            self.assertEqual(n, 0)  # the only due row was already answered

    # ---- outbreaks
    def mine(self):
        return [a for a in self.client.get("/api/v1/outbreaks").json()["alerts"] if a["condition"] == self.condition]

    def test_outbreak_needs_three_fields_and_ignores_rejected_results(self):
        mine = self.field_at(30.90, 75.85, "Home plot")
        self.act_as(self.neighbour)
        near_a = self.field_at(30.95, 75.85)
        near_b = self.field_at(30.85, 75.90)
        far = self.field_at(28.60, 77.20)
        self.add_analysis(self.neighbour, near_a)
        rejected = self.add_analysis(self.neighbour, near_b)
        self.add_analysis(self.neighbour, far)
        with SessionLocal() as db:
            now = datetime.now(timezone.utc)
            db.add(AnalysisFeedback(analysis_id=rejected, owner_id=self.neighbour, verdict="INCORRECT", expected_condition="Leaf spot", created_at=now, updated_at=now))
            db.commit()
        self.act_as(self.farmer)
        self.add_analysis(self.farmer, mine)
        self.assertEqual(self.mine(), [])
        self.add_analysis(self.neighbour, near_b, confidence=0.3)  # low confidence, unconfirmed: not counted
        self.assertEqual(self.mine(), [])
        self.add_analysis(self.neighbour, near_b, confidence=0.9)
        alerts = self.mine()
        self.assertEqual(len(alerts), 1)
        alert = alerts[0]
        self.assertEqual((alert["condition"], alert["fields_affected"], alert["includes_your_field"]), (self.condition, 3, True))
        self.assertIn(alert["within_km"], (5, 10))
        self.assertNotIn("field_ids", alert)
        with SessionLocal() as db:
            first = workflows.notify_outbreaks(db)
            db.commit()
            second = workflows.notify_outbreaks(db)
            db.commit()
            mine_notes = db.scalars(select(UserNotification).where(UserNotification.owner_id == self.farmer, UserNotification.notification_type == "outbreak_alert",
                                                                   UserNotification.title.startswith(self.condition))).all()
        self.assertGreaterEqual(first, 1)
        self.assertEqual(second, 0)
        self.assertEqual(len(mine_notes), 1)


if __name__ == "__main__":
    unittest.main()
