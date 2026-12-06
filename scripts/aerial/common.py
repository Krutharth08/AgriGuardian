"""Shared paths, logging, dataset registry and resumable downloads for scripts/aerial/.

Python standard library only (urllib), so it runs in the project's Windows .venv as is.
Licences were checked on 2026-12-02; sources and evidence are in docs/ml/aerial_model.md.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

# Verify HTTPS against the operating system's certificate store when the
# `truststore` package is available (it is in the project's .venv). Some
# publisher servers do not send their intermediate certificate, which Python's
# bundled store cannot complete but the Windows store can. Verification stays on.
try:  # pragma: no cover - depends on the host
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
RAW = ROOT / "datasets" / "raw" / "aerial"          # downloads (one folder per dataset key)
OWN = ROOT / "datasets" / "aerial_own"              # the owner's own labelled drone footage
PROC = ROOT / "datasets" / "processed" / "aerial"   # manifests + normalised PNGs, per `detects`
MODELS = ROOT / "models" / "vision" / "aerial"
USER_AGENT = "AgriGuardian-aerial-fetch/1"
_LOG_FILES: list[Path] = []

# fetch: "https" = direct download in the default pipeline; "manual" = never downloaded automatically.
# commercial_ok: licence allows use in a commercial product (with attribution where required).
REGISTRY: dict[str, dict] = {
    "weedsgalore": {
        "title": "WeedsGalore: multispectral, multitemporal UAV crop/weed segmentation (maize)",
        "licence": "CC BY 4.0", "commercial_ok": True, "default": True, "fetch": "https",
        "url": "https://doidata.gfz.de/weedsgalore_e_celikkan_2024/weedsgalore-dataset.zip",
        "file": "weedsgalore-dataset.zip", "md5": None, "approx_mb": 321,
        "licence_evidence": "GitHub GFZ/weedsgalore README: 'distributed under the Creative Commons Attribution (CC BY) Licence'; GFZ README.md: CC BY 4.0",
        "detects": "weed", "gsd_cm": 0.25, "country": "DE", "crop": "maize",
        "attribution": "E. Celikkan et al., WeedsGalore, WACV 2025, arXiv:2502.13103; data: GFZ Data Services",
    },
    "cofly": {
        "title": "CoFly-WeedDB: UAV RGB images of weeds in a cotton field",
        "licence": "CC BY 4.0", "commercial_ok": True, "default": True, "fetch": "https",
        "url": "https://zenodo.org/records/6697343/files/CoFly-WeedDB.zip?download=1",
        "file": "CoFly-WeedDB.zip", "md5": "006db24a62311a9bdf5636b92a8c0da3", "approx_mb": 1200,
        "licence_evidence": "Zenodo record 6697343: Creative Commons Attribution 4.0 International. (The GitHub repo CoFly-Project/CoFly-WeedDB shows GPL-3.0; the Zenodo copy is used.)",
        "detects": "weed", "gsd_cm": None, "country": None, "crop": "cotton",
        "gsd_note": "flight altitude 5 m stated by the authors; GSD not published, so this source is used for training/validation only",
        "attribution": "M. Krestenitis et al., CoFly-WeedDB, Data in Brief 2022; doi:10.5281/zenodo.6697343",
    },
    "agriculture_vision": {
        "title": "Agriculture-Vision (IntelinAir) aerial farmland anomaly segmentation",
        "licence": "Agriculture-Vision Dataset Terms of Use (non-commercial research only)", "commercial_ok": False,
        "default": False, "fetch": "manual", "research_only": True,
        "url": "s3://intelinair-data-releases/agriculture-vision/cvpr_challenge_2021/ (aws s3 sync --no-sign-request)",
        "licence_evidence": "Terms of Use PDF: licence 'for the sole purpose of developing non-commercial research applications'; may not be used 'in connection with any commercial product or service'",
        "detects": "crop_stress", "gsd_cm": 10.0, "country": "US", "crop": "corn/soybean",
    },
    "weedmap": {
        "title": "WeedMap (ETH Zurich) multispectral sugar beet crop/weed maps",
        "licence": "not stated on the official project page; ETH Research Collection record could not be checked", "commercial_ok": False,
        "default": False, "fetch": "manual",
        "url": "https://doi.org/10.3929/ethz-c-000788571",
        "licence_evidence": "projects.asl.ethz.ch/datasets/weedmap-2018 shows no licence (checked 2026-12-02)",
        "detects": "weed", "gsd_cm": 1.0, "country": "DE/CH", "crop": "sugar beet",
    },
    "pdt": {
        "title": "PDT: UAV pest/disease tree detection (pine forest, 150 m)",
        "licence": "CC BY 4.0 (Hugging Face dataset tag)", "commercial_ok": True, "default": False, "fetch": "manual",
        "url": "https://huggingface.co/datasets/qwer0213/PDT_dataset",
        "licence_evidence": "HF dataset metadata license: cc-by-4.0; paper/GitHub state none",
        "detects": "disease_symptom", "gsd_cm": None, "country": "CN", "crop": "pine trees",
        "excluded_because": "forest trees at 150 m with bounding boxes; not field crops, no masks, GSD not published",
    },
    "cwc": {
        "title": "CWC: Common Weed and Crop (compiled)",
        "licence": "CC BY 4.0 tag on HF, but compiled from third-party sources whose terms are not stated", "commercial_ok": False,
        "default": False, "fetch": "manual", "url": "https://huggingface.co/datasets/qwer0213/CWC_dataset",
        "detects": "weed", "gsd_cm": None, "country": None, "crop": "mixed",
        "excluded_because": "ground-level close-ups (800x600), not UAV; upstream licences unverified",
    },
    "indian_paddy": {
        "title": "UAV multispectral + RGB multi-stage paddy dataset, Krishna district, Andhra Pradesh (arXiv 2601.01084)",
        "licence": "CC BY 4.0 (IEEE DataPort page)", "commercial_ok": True, "default": False, "fetch": "manual",
        "url": "https://ieee-dataport.org/documents/indian-multi-stage-paddy-crop-tracking-based-uav-multispectral-and-rgb-image-dataset (doi:10.21227/475s-fq42)",
        "detects": None, "gsd_cm": 1.0, "country": "IN", "crop": "rice",
        "excluded_because": "IEEE DataPort subscription/login required, ~327 GB, and NO disease/pest/weed labels (growth stages only). Usable only after the owner labels a subset (see labelling loop).",
    },
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add_log_file(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path not in _LOG_FILES:
        _LOG_FILES.append(path)


def log(message: str) -> None:
    line = f"{now()} {message}"
    print(line, flush=True)
    for path in list(_LOG_FILES):
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
        except OSError:
            _LOG_FILES.remove(path)   # log folder vanished; keep printing to the console


def file_hash(path: Path, algorithm: str = "sha256") -> str:
    digest = hashlib.new(algorithm)
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=False), encoding="utf-8")
    tmp.replace(path)


def download(url: str, target: Path, *, md5: str | None = None, retries: int = 6) -> None:
    """Resumable HTTP(S) download (Range requests) to `target` via `target.part`. Never deletes data
    other than its own `.part` file after a checksum mismatch."""
    if target.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    for attempt in range(1, retries + 1):
        done = partial.stat().st_size if partial.is_file() else 0
        headers = {"User-Agent": USER_AGENT}
        if done:
            headers["Range"] = f"bytes={done}-"
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=120) as response:
                status = getattr(response, "status", 200)
                if done and status != 206:
                    log(f"  server ignored resume (HTTP {status}); restarting {target.name}")
                    done = 0
                total = response.headers.get("Content-Length")
                total = int(total) + done if total else None
                log(f"Downloading {url} -> {target.relative_to(ROOT)} (from byte {done:,}{f' of {total:,}' if total else ''})")
                last = time.time()
                with partial.open("ab" if done else "wb") as handle:
                    while True:
                        block = response.read(1 << 20)
                        if not block:
                            break
                        handle.write(block)
                        done += len(block)
                        if time.time() - last > 15:
                            last = time.time()
                            log(f"  {target.name}: {done / 1e6:,.0f}{f' / {total / 1e6:,.0f}' if total else ''} MB")
                if total and done < total:
                    raise IOError(f"connection closed at {done} of {total} bytes")
            break
        except (urllib.error.URLError, IOError, TimeoutError, ConnectionError) as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 416 and partial.is_file():
                break   # range not satisfiable: the part file is already complete
            if attempt == retries:
                raise
            wait = min(300, 10 * 2 ** (attempt - 1))
            log(f"  download error ({type(exc).__name__}: {exc}); retry {attempt}/{retries - 1} in {wait}s")
            time.sleep(wait)
    if md5:
        actual = file_hash(partial, "md5")
        if actual != md5:
            bad = partial.with_name(partial.name + f".bad-{int(time.time())}")
            partial.replace(bad)   # kept for inspection, never silently deleted
            raise RuntimeError(f"MD5 mismatch for {target.name}: {actual} != {md5} (kept as {bad.name})")
    partial.replace(target)


def safe_extract(zip_path: Path, out_dir: Path) -> int:
    """Extract without path traversal. Existing files are left untouched. Returns members written."""
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir.resolve()
    written = 0
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            target = (out_dir / info.filename).resolve()
            if base not in target.parents:
                raise RuntimeError(f"unsafe path in archive: {info.filename}")
            if os.name == "nt" and len(str(target)) > 250:
                raise RuntimeError(f"path too long for Windows ({len(str(target))} chars): move the repository to a shorter folder, e.g. C:\\ag")
            if target.is_file() and target.stat().st_size == info.file_size:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("wb") as handle:
                while True:
                    block = source.read(1 << 20)
                    if not block:
                        break
                    handle.write(block)
            written += 1
    return written
