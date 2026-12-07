"""Download the openly licensed v4 training data (run on the training PC, resumable).

    .\\.venv\\Scripts\\python.exe scripts\\v4\\fetch_v4.py

- iNatAg-mini species archives (Apache-2.0) for crop identification -> datasets/raw/v4/inatag_mini/<species>/
- Project-AgML leaf-disease sets (licence checked against ALLOWED_LICENSES) -> datasets/raw/v4/agml/<set>/
  Only the raw (non-augmented) images are used; at most `cap` images per label are kept.
Nothing outside datasets/raw/v4/ is written. Re-running skips finished downloads.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from huggingface_hub import hf_hub_download, list_repo_files
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sources_v4 import AGML_SETS, ALLOWED_LICENSES, INAT_CROPS, INAT_OTHER, INAT_PER_SPECIES_CAP  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "datasets" / "raw" / "v4"
CACHE = RAW / "_downloads"
LOG = RAW / "fetch_log.jsonl"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
INAT_REPO = "Project-AgML/iNatAg-mini"


def log(event: str, **fields) -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    record = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
    print(json.dumps(record, ensure_ascii=False), flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "label"


def readme_license(repo: str) -> str | None:
    path = hf_hub_download(repo, "README.md", repo_type="dataset", cache_dir=CACHE)
    match = re.search(r"^license:\s*([\w.\-]+)", Path(path).read_text(encoding="utf-8", errors="replace"), re.M)
    return match.group(1).lower() if match else None


def save_image(data: bytes, folder: Path) -> Path | None:
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
            fmt = (image.format or "JPEG").lower()
    except Exception:
        return None
    suffix = {"jpeg": ".jpg", "png": ".png", "webp": ".webp", "bmp": ".bmp"}.get(fmt, ".jpg")
    digest = hashlib.sha256(data).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{digest[:20]}{suffix}"
    if not target.exists():
        target.write_bytes(data)
    return target


def fetch_inat(species: str) -> None:
    target = RAW / "inatag_mini" / species
    if (target / ".done").exists():
        return
    try:
        archive = hf_hub_download(INAT_REPO, f"{species}.zip", repo_type="dataset", cache_dir=CACHE)
    except Exception as error:  # a missing species must not stop the whole run
        log("inat_missing", species=species, error=str(error)[:200])
        return
    kept = 0
    with zipfile.ZipFile(archive) as bundle:
        names = sorted(n for n in bundle.namelist() if Path(n).suffix.lower() in IMAGE_SUFFIXES)
        for name in names[:INAT_PER_SPECIES_CAP]:
            if save_image(bundle.read(name), target):
                kept += 1
    (target / ".done").write_text(str(kept), encoding="utf-8")
    Path(archive).unlink(missing_ok=True)  # the extracted images are kept; the archive copy is not needed
    log("inat_done", species=species, images=kept)


def pick_files(files: list[str], config_dir: str | None) -> tuple[list[str], str]:
    def usable(name: str) -> bool:
        return "augment" not in name.lower()
    if config_dir:
        chosen = [f for f in files if f.startswith(config_dir.rstrip("/") + "/")]
    else:
        chosen = [f for f in files if f.startswith("data/")] or [f for f in files if usable(f)]
    parquet = sorted(f for f in chosen if f.endswith(".parquet") and usable(f))
    if parquet:
        return parquet, "parquet"
    images = sorted(f for f in chosen if Path(f).suffix.lower() in IMAGE_SUFFIXES and usable(f))
    return images, "imagefolder"


def fetch_agml(spec: dict) -> None:
    repo = spec["repo"]
    target = RAW / "agml" / repo.split("/")[-1]
    if (target / ".done").exists():
        return
    licence = readme_license(repo)
    if licence not in ALLOWED_LICENSES:
        log("agml_skipped_licence", repo=repo, licence=licence)
        return
    files, kind = pick_files(list_repo_files(repo, repo_type="dataset"), spec.get("config_dir"))
    if not files:
        log("agml_no_files", repo=repo)
        return
    cap = spec["cap"]
    counts: dict[tuple, int] = {}
    rows = []

    def keep(data: bytes, label: str, crop_value: str | None):
        key = (label, crop_value)
        if counts.get(key, 0) >= cap:
            return
        path = save_image(data, target / slug(label))
        if path:
            counts[key] = counts.get(key, 0) + 1
            rows.append({"path": path.relative_to(ROOT).as_posix(), "label": label, "crop_value": crop_value})

    if kind == "parquet":
        import pyarrow.parquet as pq
        for name in files:
            local = hf_hub_download(repo, name, repo_type="dataset", cache_dir=CACHE)
            parquet = pq.ParquetFile(local)
            meta = json.loads((parquet.schema_arrow.metadata or {}).get(b"huggingface", b"{}") or b"{}")
            features = meta.get("info", {}).get("features", {})
            names = features.get("label", {}).get("names") or spec.get("label_names")
            columns = ["image", "label"] + ([spec["crop_column"]] if spec.get("crop_column") else [])
            for batch in parquet.iter_batches(batch_size=64, columns=columns):
                for record in batch.to_pylist():
                    image = record.get("image") or {}
                    data = image.get("bytes") if isinstance(image, dict) else None
                    if not data:
                        continue
                    label = record["label"]
                    label = names[label] if names and isinstance(label, int) else str(label)
                    crop_value = str(record.get(spec.get("crop_column")) or "").strip().lower() if spec.get("crop_column") else None
                    keep(data, label, crop_value)
            Path(local).unlink(missing_ok=True)
    else:
        for name in files:
            label = Path(name).parent.name
            local = hf_hub_download(repo, name, repo_type="dataset", cache_dir=CACHE)
            keep(Path(local).read_bytes(), label, None)
    import csv
    with (target / "manifest.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["path", "label", "crop_value"])
        writer.writeheader()
        writer.writerows(rows)
    (target / "LICENSE.txt").write_text(f"{licence}\nSource: https://huggingface.co/datasets/{repo}\n", encoding="utf-8")
    (target / ".done").write_text(str(len(rows)), encoding="utf-8")
    log("agml_done", repo=repo, licence=licence, kind=kind, images=len(rows),
        per_label={f"{k[0]}|{k[1]}": v for k, v in sorted(counts.items(), key=lambda kv: str(kv[0]))})


def main() -> None:
    log("start", inat_species=sum(len(v) for v in INAT_CROPS.values()) + len(INAT_OTHER), agml_sets=len(AGML_SETS))
    for spec in AGML_SETS:
        try:
            fetch_agml(spec)
        except Exception as error:
            log("agml_failed", repo=spec["repo"], error=str(error)[:300])
    species = [s for group in INAT_CROPS.values() for s in group] + INAT_OTHER
    for index, name in enumerate(species, 1):
        fetch_inat(name)
        if index % 10 == 0:
            log("inat_progress", done=index, total=len(species))
    log("finished")


if __name__ == "__main__":
    main()
