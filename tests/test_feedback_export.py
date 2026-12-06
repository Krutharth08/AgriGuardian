"""Label rules for scripts/export_reviewed_feedback.py (no database needed)."""
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import export_reviewed_feedback as export  # noqa: E402

CLASSES = ["Aphid", "Brown Spot", "Mosaic Virus"]


def pair(review, verified=None, disease=None, health="unhealthy", image="a.jpg"):
    feedback = SimpleNamespace(review_status=review, verified_condition=verified, reviewed_at=datetime.now(timezone.utc))
    analysis = SimpleNamespace(id=uuid4(), disease_name=disease, health_status=health, image_path=image, crop_name="Rice")
    return feedback, analysis


class FeedbackExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ("a.jpg", "b.jpg", "c.jpg", "d.jpg", "e.jpg", "f.jpg"):
            (self.root / name).write_bytes(name.encode())

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_reviewed_labels_are_exported_and_unknown_labels_are_not_guessed(self):
        pairs = [
            pair("CORRECTED", verified="mosaic virus", disease="Aphid", image="a.jpg"),
            pair("CONFIRMED", disease="Brown Spot", image="b.jpg"),
            pair("CONFIRMED", disease=None, health="healthy", image="c.jpg"),
            pair("REJECTED", verified="Aphid", disease="Aphid", image="d.jpg"),
            pair("UNREVIEWED", disease="Aphid", image="e.jpg"),
            pair("CORRECTED", verified="Zinc deficiency", image="f.jpg"),
            pair("CONFIRMED", disease="Aphid", image="missing.jpg"),
        ]
        rows, unmatched = export.build_rows(pairs, CLASSES, root=self.root)
        labels = {row["image_file"]: (row["condition"], row["health_label"]) for row in rows}
        self.assertEqual(labels, {"a.jpg": ("Mosaic Virus", "Unhealthy"), "b.jpg": ("Brown Spot", "Unhealthy"), "c.jpg": (None, "Healthy")})
        self.assertEqual(sorted(item["reason"] for item in unmatched), ["image file missing", "not in the 24-class ontology"])
        self.assertTrue(all(len(row["sha256"]) == 64 for row in rows))

    def test_export_refuses_without_consent_flag(self):
        argv = sys.argv
        sys.argv = ["export_reviewed_feedback.py"]
        try:
            with self.assertRaises(SystemExit) as raised:
                export.main()
            self.assertIn("consent", str(raised.exception))
        finally:
            sys.argv = argv


if __name__ == "__main__":
    unittest.main()
