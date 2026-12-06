"""Download the CC BY 4.0 external datasets for AgriGuardian v3 and record provenance.

Run from the repository root with the project virtual environment:
    .\\.venv\\Scripts\\python.exe scripts\\v3\\fetch_external.py

Stage 1 (default): GPU report, papaya dataset raw images, PlantDoc images, Ghana dataset file listing.
Stage 2 (--ghana): download only the Ghana files listed in datasets/raw/mendeley_ghana_crop_pest/selected_files.json.
Nothing existing is modified; downloads are skipped when a complete file is already present.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "datasets" / "raw"
LOG = ROOT / "datasets" / "raw" / "v3_fetch_log.txt"
API = "https://data.mendeley.com/public-api/datasets"
PAPAYA = {
    "dataset_id": "3kwgxg4stb",
    "version": 1,
    "doi": "10.17632/3kwgxg4stb.1",
    "title": "Papaya Leaf Disease Image Dataset",
    "license": "CC BY 4.0",
    "file": "new.zip",
    "size": 602492938,
    "url": "https://data.mendeley.com/public-files/datasets/3kwgxg4stb/files/30d8a718-d602-4bd1-9531-418783679433/file_downloaded",
}
GHANA_ID = "bwh3zbpkpv"
PLANTDOC = {
    "title": "PlantDoc: A Dataset for Visual Plant Disease Detection",
    "source": "https://github.com/pratikkayal/PlantDoc-Dataset",
    "commit_checked": "5467f6012d78d1c446145d5f582da6096f852ae8",
    "license": "CC BY 4.0",
    "url": "https://codeload.github.com/pratikkayal/PlantDoc-Dataset/zip/refs/heads/master",
    "attribution": "Singh et al., PlantDoc: A Dataset for Visual Plant Disease Detection, CoDS-COMAD 2020",
}


def log(message: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def get_json(url: str):
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "AgriGuardian-v3-fetch"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, target: Path, expected_size: int | None) -> None:
    if target.is_file() and expected_size and target.stat().st_size == expected_size:
        log(f"Already downloaded: {target.relative_to(ROOT)}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "AgriGuardian-v3-fetch"})
    log(f"Downloading {url} -> {target.relative_to(ROOT)}")
    started = time.time()
    with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as handle:
        total = int(response.headers.get("Content-Length") or expected_size or 0)
        done, last = 0, 0.0
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            handle.write(block)
            done += len(block)
            if time.time() - last > 10:
                last = time.time()
                log(f"  {done / 1e6:,.0f} / {total / 1e6:,.0f} MB")
    if expected_size and partial.stat().st_size != expected_size:
        raise RuntimeError(f"Size mismatch for {target.name}: {partial.stat().st_size} != {expected_size}")
    partial.replace(target)
    log(f"  done in {time.time() - started:,.0f}s")


def extract_plantdoc_short(zip_path: Path, target_root: Path) -> None:
    """Extract train/test images with short names; some originals exceed Windows' 260-character path limit."""
    import csv
    import os
    import re
    rows = []
    base = target_root / "PlantDoc-Dataset-master"
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            name = info.filename
            if info.is_dir() or not name.startswith(("PlantDoc-Dataset-master/train/", "PlantDoc-Dataset-master/test/")):
                continue
            _, split, label, filename = name.split("/", 3)
            stem, ext = os.path.splitext(filename)
            short = re.sub(r"[^A-Za-z0-9]+", "-", stem)[:40].strip("-") + "-" + hashlib.sha1(name.encode()).hexdigest()[:8] + ext.lower()
            target = base / split / label / short
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("wb") as handle:
                handle.write(source.read())
            rows.append((split, label, short, filename))
    with (target_root / "name_map.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["split", "class", "short_name", "original_name"])
        writer.writerows(rows)
    (target_root / "COMPLETE").write_text(str(len(rows)), encoding="utf-8")
    log(f"PlantDoc extracted: {len(rows)} images")


def write_provenance(folder: Path, record: dict) -> None:
    (folder / "PROVENANCE.json").write_text(json.dumps(record, indent=2), encoding="utf-8")


def stage_one() -> None:
    try:
        import torch
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            log(f"GPU: {torch.cuda.get_device_name(0)}; VRAM {props.total_memory / 1024**3:.1f} GB; torch {torch.__version__}; CUDA {torch.version.cuda}")
        else:
            log(f"GPU: none visible to torch {torch.__version__}; training would fall back to CPU")
    except Exception as exc:  # report, do not stop downloads
        log(f"GPU check failed: {type(exc).__name__}: {exc}")

    papaya_dir = RAW / "mendeley_papaya_leaf_disease"
    zip_path = papaya_dir / PAPAYA["file"]
    download(PAPAYA["url"], zip_path, PAPAYA["size"])
    extract_dir = papaya_dir / "extracted"
    if not extract_dir.is_dir():
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(extract_dir)
        log(f"Extracted {zip_path.name}")
    write_provenance(papaya_dir, {**PAPAYA, "zip_sha256": sha256(zip_path),
                                  "downloaded_at": datetime.now(timezone.utc).isoformat(),
                                  "attribution": "Hasan Al Banna et al., Papaya Leaf Disease Image Dataset, Mendeley Data, V1, doi:10.17632/3kwgxg4stb.1"})
    listing = sorted(str(p.relative_to(extract_dir)) for p in extract_dir.rglob("*") if p.is_file())
    (papaya_dir / "file_listing.txt").write_text("\n".join(listing), encoding="utf-8")
    log(f"Papaya files extracted: {len(listing)}")

    plantdoc_dir = RAW / "plantdoc"
    plantdoc_extract = plantdoc_dir / "extracted_short"
    if not (plantdoc_extract / "COMPLETE").is_file():
        plantdoc_zip = plantdoc_dir / "PlantDoc-Dataset-master.zip"
        if not (plantdoc_zip.is_file() and plantdoc_zip.stat().st_size > 900_000_000):
            download(PLANTDOC["url"], plantdoc_zip, None)
        extract_plantdoc_short(plantdoc_zip, plantdoc_extract)
        write_provenance(plantdoc_dir, {**PLANTDOC, "zip_sha256": sha256(plantdoc_zip),
                                        "downloaded_at": datetime.now(timezone.utc).isoformat(),
                                        "note": "Images extracted with shortened file names (Windows path limit); see extracted_short/name_map.csv"})
    else:
        log("PlantDoc already extracted")

    ghana_dir = RAW / "mendeley_ghana_crop_pest"
    ghana_dir.mkdir(parents=True, exist_ok=True)
    found = {}
    for version in (1, 2, 3):
        try:
            found[f"dataset_v{version}"] = get_json(f"{API}/{GHANA_ID}?version={version}")
        except Exception as exc:
            found[f"dataset_v{version}_error"] = f"{type(exc).__name__}: {exc}"
            continue
        for kind, url in (("folders", f"{API}/{GHANA_ID}/folders?version={version}"),
                          ("root_files", f"{API}/{GHANA_ID}/files?folder_id=root&version={version}")):
            try:
                found[f"{kind}_v{version}"] = get_json(url)
            except Exception as exc:
                found[f"{kind}_v{version}_error"] = f"{type(exc).__name__}: {exc}"
        folders = found.get(f"folders_v{version}") or []
        for folder in folders if isinstance(folders, list) else []:
            try:
                found[f"files_v{version}_{folder['id']}"] = get_json(f"{API}/{GHANA_ID}/files?folder_id={folder['id']}&version={version}")
            except Exception as exc:
                found[f"files_v{version}_{folder['id']}_error"] = f"{type(exc).__name__}: {exc}"
    (ghana_dir / "listing.json").write_text(json.dumps(found, indent=2), encoding="utf-8")
    log(f"Ghana dataset listing saved ({len(found)} entries). Stage 1 complete.")


def stage_ghana() -> None:
    ghana_dir = RAW / "mendeley_ghana_crop_pest"
    selection = json.loads((ghana_dir / "selected_files.json").read_text(encoding="utf-8"))
    for item in selection["files"]:
        target = ghana_dir / item["filename"]
        download(item["download_url"], target, item.get("size"))
        if target.suffix.lower() == ".zip":
            out = ghana_dir / "extracted" / target.stem
            if not out.is_dir():
                with zipfile.ZipFile(target) as archive:
                    archive.extractall(out)
                log(f"Extracted {target.name}")
    write_provenance(ghana_dir, {"dataset_id": GHANA_ID, "title": "Dataset for Crop Pest and Disease Detection",
                                 "doi": selection.get("doi", "10.17632/bwh3zbpkpv"), "license": "CC BY 4.0",
                                 "files": selection["files"], "downloaded_at": datetime.now(timezone.utc).isoformat()})
    log("Ghana selected files complete.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ghana", action="store_true", help="download the files chosen in selected_files.json")
    args = parser.parse_args()
    try:
        stage_ghana() if args.ghana else stage_one()
    except Exception as exc:
        log(f"FAILED: {type(exc).__name__}: {exc}")
        sys.exit(1)
