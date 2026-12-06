"""End-to-end smoke test of scripts/aerial on a TINY SYNTHETIC dataset (test-only).

The "WeedsGalore"/"CoFly" folders below are fabricated random images and masks laid out like the
real archives, written to a temp dir. Training runs 2 epochs on CPU from random weights. The
resulting numbers are meaningless and are only checked for structure and gate behaviour.
"""
import csv
import hashlib
import http.server
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "aerial"))

import build_aerial_manifests as bam  # noqa: E402
import common  # noqa: E402
import evaluate_aerial  # noqa: E402
import train_aerial  # noqa: E402


def blob_image(rng, h, w):
    base = rng.integers(60, 120, (h // 4, w // 4, 3), dtype=np.uint8)
    return np.kron(base, np.ones((4, 4, 1), np.uint8))[:h, :w]


def make_fake_raw(raw: Path) -> None:
    rng = np.random.default_rng(0)
    # WeedsGalore-like: per-band PNGs + semantics (0 bg, 1 maize, 2-5 weeds), two dates
    for date in ("2023-05-25", "2023-06-08"):
        d = raw / "weedsgalore" / "x" / "weedsgalore-dataset" / date
        (d / "images").mkdir(parents=True); (d / "semantics").mkdir(parents=True)
        for i in range(3):
            stem = f"{date}_{i:04d}"
            img = blob_image(rng, 96, 96)
            for b, band in enumerate("RGB"):
                Image.fromarray(img[..., b]).save(d / "images" / f"{stem}_{band}.png")
            for band in ("NIR", "RE"):
                Image.fromarray(img[..., 0]).save(d / "images" / f"{stem}_{band}.png")
            sem = np.zeros((96, 96), np.uint8); sem[10:30, 10:30] = 1; sem[50:70, 50:70] = 2 + i % 4
            Image.fromarray(sem).save(d / "semantics" / f"{stem}.png")
    (raw / "weedsgalore" / "COMPLETE").write_text("test")
    # CoFly-like: images/*.jpg + labels_1d/*.png (0..3)
    d = raw / "cofly" / "x" / "CoFly-WeedDB"
    (d / "images").mkdir(parents=True); (d / "labels_1d").mkdir(parents=True)
    for i in range(14):
        img = blob_image(rng, 72, 128)
        lab = np.zeros((72, 128), np.uint8); lab[20:40, 30:60] = 1 + i % 3
        img[20:40, 30:60] = (30, 200, 30)   # learnable signal
        Image.fromarray(img).save(d / "images" / f"frame_{i:03d}.jpg")
        Image.fromarray(lab).save(d / "labels_1d" / f"frame_{i:03d}.png")
    (raw / "cofly" / "COMPLETE").write_text("test")


class PipelineSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.raw, cls.data, cls.out = base / "raw", base / "proc", base / "model"
        make_fake_raw(cls.raw)
        cls.summary = bam.build("weed", cls.data, raw=cls.raw, own=base / "no_own")

    @classmethod
    def tearDownClass(cls):
        common._LOG_FILES.clear()
        cls.tmp.cleanup()

    def test_01_splits_are_site_isolated_and_frozen(self):
        rows = {name: list(csv.DictReader((self.data / f"{name}.csv").open(encoding="utf-8"))) for name in ("train", "val", "test")}
        sites = {name: {r["site"] for r in members} for name, members in rows.items()}
        self.assertEqual(sites["test"], {"weedsgalore/maize-field"})   # only site with a published GSD
        self.assertFalse(sites["test"] & (sites["train"] | sites["val"]))
        self.assertEqual(len(rows["test"]), 6); self.assertGreater(len(rows["train"]), 0); self.assertGreater(len(rows["val"]), 0)
        record = json.loads((self.data / "split_record.json").read_text())
        again = bam.build("weed", self.data, raw=self.raw, own=Path(self.tmp.name) / "no_own")
        self.assertEqual(again["test_split_sha256"], record["test_split_sha256"])
        mask = np.array(Image.open(ROOT / rows["test"][0]["mask"]) if not Path(rows["test"][0]["mask"]).is_absolute() else Image.open(rows["test"][0]["mask"]))
        self.assertTrue(set(np.unique(mask).tolist()) <= {0, 1, 255})
        self.assertTrue(self.summary["dataset_licences"]["cofly"]["used_for_training"])
        self.assertFalse(self.summary["dataset_licences"]["weedsgalore"]["used_for_training"])

    def test_02_unmapped_mask_value_stops_build(self):
        with self.assertRaises(ValueError):
            bam.map_mask(np.array([[0, 9]], np.uint8), bam.COFLY_TABLE, "x.png")

    def test_03_train_and_evaluate_end_to_end(self):
        args = ["--data", str(self.data), "--out", str(self.out), "--epochs", "2", "--crop", "64", "--batch", "4",
                "--samples-per-epoch", "8", "--workers", "0", "--device", "cpu", "--no-pretrained"]
        self.assertEqual(train_aerial.main(args), 0)
        evaluation = json.loads((self.out / "evaluation.json").read_text())
        self.assertEqual(evaluation["status"], "pre_registered")
        self.assertFalse(evaluation["releasable"])
        self.assertNotIn("test", evaluation["metrics"])        # test split untouched before pre-registration
        self.assertEqual(evaluation["release_bar"]["patch_recall_min"], 0.85)
        self.assertIsNone(evaluation["gsd_cm_range"])           # training source (CoFly-like) has no published GSD
        self.assertTrue(0.05 <= evaluation["operating_threshold"] <= 0.95)

        self.assertEqual(evaluate_aerial.main(["--out", str(self.out), "--data", str(self.data), "--device", "cpu"]), 0)
        evaluation = json.loads((self.out / "evaluation.json").read_text())
        self.assertEqual(evaluation["status"], "evaluated")
        self.assertFalse(evaluation["releasable"])
        self.assertIn("Indian", evaluation["not_releasable_reason"])
        for key in ("releasable", "release_bar", "metrics", "per_dataset", "operating_threshold", "abstain_band", "gsd_cm_range",
                    "detects", "dataset_licences", "test_split_sha256"):
            self.assertIn(key, evaluation)
        self.assertIn("test:weedsgalore", evaluation["per_dataset"])
        self.assertTrue((self.out / "test_per_image.csv").is_file())

        # never overwrite an evaluated model; evaluation runs once
        before = (self.out / "best.pth").read_bytes()
        self.assertEqual(train_aerial.main(args), 2)
        self.assertEqual((self.out / "best.pth").read_bytes(), before)
        self.assertEqual(evaluate_aerial.main(["--out", str(self.out), "--data", str(self.data), "--device", "cpu"]), 0)

        # the app gate refuses this model
        from backend.app.services import aerial_inference as ai
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"AGRIGUARDIAN_AERIAL_CHECKPOINT": str(self.out / "best.pth")}):
            ai.reset(); ai.load()
            self.assertEqual(ai.status()["state"], "disabled_below_release_bar")
            ai.reset()

    def test_04_tampered_test_split_is_refused(self):
        out = Path(self.tmp.name) / "model2"
        test_csv = self.data / "test.csv"
        original = test_csv.read_bytes()
        try:
            test_csv.write_bytes(original.replace(b"weedsgalore/maize-field", b"weedsgalore/other-field", 1))
            code = train_aerial.main(["--data", str(self.data), "--out", str(out), "--epochs", "1", "--crop", "64",
                                      "--samples-per-epoch", "4", "--batch", "4", "--workers", "0", "--device", "cpu", "--no-pretrained"])
            self.assertEqual(code, 3)
        finally:
            test_csv.write_bytes(original)


class RangeHandler(http.server.BaseHTTPRequestHandler):
    payload = b""

    def log_message(self, *args):
        pass

    def do_GET(self):
        data = self.payload
        start = 0
        if "Range" in self.headers:
            start = int(self.headers["Range"].split("=")[1].split("-")[0])
            self.send_response(206)
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        self.wfile.write(data[start:])


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        RangeHandler.payload = bytes(range(256)) * 4000
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/file.zip"
        self.root_patch = common.ROOT
        common.ROOT = self.dir

    def tearDown(self):
        common.ROOT = self.root_patch
        self.server.shutdown()
        self.tmp.cleanup()

    def test_resume_and_md5(self):
        target = self.dir / "a" / "file.zip"
        target.parent.mkdir()
        (target.parent / "file.zip.part").write_bytes(RangeHandler.payload[:1000])   # interrupted earlier
        common.download(self.url, target, md5=hashlib.md5(RangeHandler.payload).hexdigest())
        self.assertEqual(target.read_bytes(), RangeHandler.payload)

    def test_md5_mismatch_keeps_file_and_raises(self):
        target = self.dir / "b.zip"
        with self.assertRaises(RuntimeError):
            common.download(self.url, target, md5="0" * 32)
        self.assertFalse(target.exists())
        self.assertTrue(any(p.name.startswith("b.zip.part.bad-") for p in self.dir.iterdir()))

    def test_safe_extract_blocks_traversal(self):
        archive = self.dir / "evil.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("../escape.txt", "x")
        with self.assertRaises(RuntimeError):
            common.safe_extract(archive, self.dir / "out")
        self.assertFalse((self.dir / "escape.txt").exists())


if __name__ == "__main__":
    unittest.main()


class OrchestratorTest(unittest.TestCase):
    """run_aerial_pipeline.py as the owner runs it (subprocesses), on synthetic data in a temp dir."""

    def test_pipeline_runs_resumes_and_writes_final_status(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            make_fake_raw(base / "raw")
            cmd = [sys.executable, str(ROOT / "scripts" / "aerial" / "run_aerial_pipeline.py"), "--skip-fetch",
                   "--raw-dir", str(base / "raw"), "--own-dir", str(base / "own"), "--data-dir", str(base / "data"),
                   "--out-dir", str(base / "v1"), "--epochs", "1", "--crop", "64", "--samples-per-epoch", "4", "--batch", "4",
                   "--workers", "0", "--device", "cpu", "--no-pretrained"]
            first = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            self.assertEqual(first.returncode, 0, first.stdout[-3000:] + first.stderr[-3000:])
            log = (base / "v1" / "pipeline_log.txt").read_text(encoding="utf-8").strip().splitlines()
            self.assertTrue(log[-1].endswith("PIPELINE_DONE releasable=false"), log[-1])
            self.assertTrue(any("stage train" in line for line in log))
            state = json.loads((base / "v1" / "pipeline_state.json").read_text())
            self.assertEqual(state["stages"]["pipeline"]["status"], "done")
            second = subprocess.run(cmd, capture_output=True, text=True, timeout=600)   # resumable: nothing redone
            self.assertEqual(second.returncode, 0)
            log2 = (base / "v1" / "pipeline_log.txt").read_text(encoding="utf-8").strip().splitlines()
            self.assertTrue(log2[-1].endswith("PIPELINE_DONE releasable=false"))
            self.assertIn("already evaluated", "\n".join(log2[len(log):]))

    def test_pipeline_failure_writes_failed_line(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cmd = [sys.executable, str(ROOT / "scripts" / "aerial" / "run_aerial_pipeline.py"), "--skip-fetch",
                   "--raw-dir", str(base / "empty"), "--own-dir", str(base / "own"), "--data-dir", str(base / "data"),
                   "--out-dir", str(base / "v1"), "--device", "cpu"]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            self.assertNotEqual(result.returncode, 0)
            last = (base / "v1" / "pipeline_log.txt").read_text(encoding="utf-8").strip().splitlines()[-1]
            self.assertIn("PIPELINE_FAILED", last)
