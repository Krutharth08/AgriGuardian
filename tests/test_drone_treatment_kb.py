"""Treatment knowledge base: schema validity of the shipped files (T1) and loader rules (T2, T3).

The entries built in these tests are synthetic fixtures with placeholder values (example.org
URLs, made-up product names). They exist only under tests/ to exercise the validator and are
never written to data/treatments/.
"""
import copy
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from backend.app.services import treatment_kb
from backend.app.services.treatment_kb import NO_VERIFIED_MESSAGE, OPERATOR_DOSE_SENTENCE, TreatmentKB, dose_text, validate_document

ROOT = Path(__file__).resolve().parents[1]
KB_DIR = ROOT / "data/treatments"
SCHEMA = json.loads((KB_DIR / "schema.json").read_text(encoding="utf-8"))

FIXTURE_CHEMICAL = {
    "id": "rice.brown_spot.test_ingredient.test_wp",
    "type": "chemical",
    "target_condition": "Brown Spot",
    "target_type": "disease",
    "product": {"active_ingredient": "TEST-INGREDIENT (fixture)", "formulation": "TEST WP", "trade_name": None, "cib_rc_registration_no": None},
    "label_dose": {"min": 1.0, "max": 2.0, "unit": "g/L", "water_volume_l_per_ha": 500},
    "phi_days": None,
    "approved_for_drone": True,
    "drone_approval": {"evidence": "fixture evidence line", "source_url": "https://example.org/fixture", "publisher_type": "CIB&RC"},
    "sources": [{"publisher": "Fixture", "publisher_type": "ICAR", "title": "Fixture", "url": "https://example.org/fixture",
                 "accessed_on": "2026-12-01", "section": "p1"}],
    "review": {"status": "verified", "reviewed_by": "Test reviewer (fixture)", "reviewed_on": "2026-12-01", "notes": None},
}
FIXTURE_NON_CHEMICAL = {
    "id": "rice.brown_spot.fixture_practice.none",
    "type": "non_chemical",
    "target_condition": "Brown Spot",
    "target_type": "disease",
    "approved_for_drone": False,
    "drone_approval": None,
    "steps": ["Fixture step"],
    "sources": FIXTURE_CHEMICAL["sources"],
    "review": {"status": "verified", "reviewed_by": "Test reviewer (fixture)", "reviewed_on": "2026-12-01", "notes": None},
}


def document(*entries, crop="Rice"):
    return {"schema_version": 1, "crop": crop, "entries": [copy.deepcopy(e) for e in entries]}


class ShippedKnowledgeBaseTests(unittest.TestCase):
    def test_schema_is_valid_and_labels_match_the_condition_models(self):
        Draft202012Validator.check_schema(SCHEMA)
        classes = set(json.loads((ROOT / "models/vision/v2_1/D/convnext_tiny/config.json").read_text())["classes"])
        v4 = ROOT / "models/vision/v4/evaluation.json"
        if v4.is_file():  # the v4 model adds conditions (blast, rust, sigatoka, ...); the schema must name every one
            classes |= set(json.loads(v4.read_text())["classes"]["condition"])
        self.assertEqual(sorted(SCHEMA["$defs"]["entry"]["properties"]["target_condition"]["enum"]), sorted(classes))

    def test_t1_every_shipped_entry_validates(self):
        for path in sorted(KB_DIR.glob("*.json")):
            if path.name == "schema.json":
                continue
            with self.subTest(file=path.name):
                doc = json.loads(path.read_text(encoding="utf-8"))
                valid, invalid = validate_document(doc, SCHEMA)
                self.assertEqual(invalid, [])
                for entry in valid:
                    # builders may only add pending_review entries; verification is a human edit (README)
                    self.assertIn(entry["review"]["status"], ("pending_review", "verified", "retired"))

    def test_shipped_kb_has_no_verified_entries_unless_reviewed(self):
        kb = TreatmentKB(KB_DIR)
        for entry in kb.state().entries.values():
            if entry.verified:
                self.assertTrue(entry.data["review"]["reviewed_by"])


class ValidatorTests(unittest.TestCase):
    def test_valid_fixture_passes(self):
        valid, invalid = validate_document(document(FIXTURE_CHEMICAL, FIXTURE_NON_CHEMICAL), SCHEMA)
        self.assertEqual(invalid, [])
        self.assertEqual(len(valid), 2)

    def test_t1_rejections(self):
        cases = {
            "no source url": lambda e: e["sources"][0].pop("url"),
            "http source": lambda e: e["sources"][0].__setitem__("url", "http://example.org/x"),
            "no sources": lambda e: e.__setitem__("sources", []),
            "no label dose": lambda e: e.pop("label_dose"),
            "no active ingredient": lambda e: e["product"].pop("active_ingredient"),
            "empty active ingredient": lambda e: e["product"].__setitem__("active_ingredient", ""),
            "drone approved without evidence": lambda e: e.__setitem__("drone_approval", None),
            "drone approval without url": lambda e: e["drone_approval"].pop("source_url"),
            "unknown condition": lambda e: e.__setitem__("target_condition", "Made Up Blight"),
            "min > max": lambda e: e["label_dose"].update(min=3.0, max=2.0),
            "verified without reviewer": lambda e: e["review"].__setitem__("reviewed_by", None),
            "bad unit": lambda e: e["label_dose"].__setitem__("unit", "tsp/acre"),
            "id not prefixed by crop": lambda e: e.__setitem__("id", "maize.brown_spot.x.y"),
            "extra key": lambda e: e.__setitem__("dose_typical", 5),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name):
                entry = copy.deepcopy(FIXTURE_CHEMICAL)
                mutate(entry)
                valid, invalid = validate_document(document(entry), SCHEMA)
                self.assertEqual(valid, [])
                self.assertEqual(len(invalid), 1)

    def test_non_chemical_cannot_be_drone_approved_or_carry_a_dose(self):
        entry = copy.deepcopy(FIXTURE_NON_CHEMICAL)
        entry["label_dose"] = FIXTURE_CHEMICAL["label_dose"]
        self.assertEqual(validate_document(document(entry), SCHEMA)[0], [])


class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="kb-test-"))
        shutil.copy(KB_DIR / "schema.json", self.dir / "schema.json")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, doc):
        (self.dir / name).write_text(json.dumps(doc), encoding="utf-8")

    def test_t2_only_verified_entries_are_served(self):
        pending = copy.deepcopy(FIXTURE_CHEMICAL)
        pending["id"] = "rice.brown_spot.pending.x"
        pending["review"] = {"status": "pending_review", "reviewed_by": None, "reviewed_on": None, "notes": None}
        self.write("rice.json", document(FIXTURE_CHEMICAL, pending))
        kb = TreatmentKB(self.dir)
        self.assertEqual([e.product_key for e in kb.verified_for("rice", "brown spot")], [FIXTURE_CHEMICAL["id"]])
        self.assertIsNone(kb.get("rice.brown_spot.pending.x"))
        self.assertIsNotNone(kb.get("rice.brown_spot.pending.x", verified_only=False))
        self.assertEqual(kb.verified_for("Rice", "False Smut"), [])
        self.assertEqual(kb.verified_for("Maize", "Brown Spot"), [])

    def test_invalid_entries_are_excluded_not_fatal_and_reload_on_change(self):
        broken = copy.deepcopy(FIXTURE_CHEMICAL)
        broken["id"] = "rice.brown_spot.broken.x"
        broken["sources"] = []
        self.write("rice.json", document(FIXTURE_CHEMICAL, broken))
        (self.dir / "maize.json").write_text("{not json", encoding="utf-8")
        kb = TreatmentKB(self.dir)
        state = kb.state()
        self.assertIn(FIXTURE_CHEMICAL["id"], state.entries)
        self.assertNotIn("rice.brown_spot.broken.x", state.entries)
        self.assertEqual(len(state.invalid), 2)
        version = kb.version
        self.write("rice.json", document(FIXTURE_NON_CHEMICAL))
        self.assertNotEqual(kb.version, version)
        self.assertNotIn(FIXTURE_CHEMICAL["id"], kb.state().entries)

    def test_duplicate_ids_are_excluded(self):
        self.write("rice.json", document(FIXTURE_CHEMICAL, FIXTURE_CHEMICAL))
        kb = TreatmentKB(self.dir)
        self.assertEqual(len(kb.state().entries), 1)
        self.assertEqual(kb.state().invalid[0]["errors"], ["duplicate id"])

    def test_missing_directory_means_empty_kb(self):
        kb = TreatmentKB(self.dir / "missing")
        self.assertEqual(kb.state().entries, {})

    def test_t3_dose_text_is_range_from_file_plus_operator_sentence(self):
        text = dose_text(FIXTURE_CHEMICAL["label_dose"])
        self.assertIn("1–2 g/L", text)
        self.assertTrue(text.endswith(OPERATOR_DOSE_SENTENCE))
        numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)}
        self.assertTrue(numbers <= {1.0, 2.0, 500.0})

    def test_estimated_quantity(self):
        self.assertEqual(treatment_kb.estimated_quantity({"min": 1, "max": 2, "unit": "g/L", "water_volume_l_per_ha": 500}, 2.0),
                         {"value": 2000.0, "unit": "g", "basis": "field_area × label max"})
        self.assertEqual(treatment_kb.estimated_quantity({"min": 1, "max": 2, "unit": "g/L", "water_volume_l_per_ha": None}, 2.0)["value"], None)
        self.assertEqual(treatment_kb.estimated_quantity({"min": 100, "max": 250, "unit": "ml/ha", "water_volume_l_per_ha": None}, 1.5)["value"], 375.0)

    def test_fallback_message_is_exact(self):
        self.assertEqual(NO_VERIFIED_MESSAGE, "No verified recommendation — contact your local KVK/agriculture officer.")


if __name__ == "__main__":
    unittest.main()
