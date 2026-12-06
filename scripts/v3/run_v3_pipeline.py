"""One command for the whole AgriGuardian v3 run (download -> dataset -> train -> compare).

    .\\.venv\\Scripts\\python.exe scripts\\v3\\run_v3_pipeline.py

Each stage is resumable: re-running skips finished downloads and cached images.
Progress is logged to datasets/raw/v3_fetch_log.txt and models/vision/v3/train_log.txt.
The app is NOT switched by this script; models/vision/v3/comparison.json records
whether each v3 model beat production on both test sets.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable
GHANA = ROOT / "datasets" / "raw" / "mendeley_ghana_crop_pest"
MAX_GHANA_BYTES = 8 * 1024**3


def run(*args: str) -> None:
    print(f"\n=== {' '.join(args)}", flush=True)
    subprocess.run([PY, *args], cwd=ROOT, check=True)


def file_entries(node):
    """Yield every file record found anywhere in the saved Mendeley listing."""
    if isinstance(node, dict):
        if "filename" in node:
            yield node
        for value in node.values():
            yield from file_entries(value)
    elif isinstance(node, list):
        for value in node:
            yield from file_entries(value)


def select_ghana() -> bool:
    listing_path = GHANA / "listing.json"
    if not listing_path.is_file():
        print("No Ghana listing; skipping that dataset.")
        return False
    listing = json.loads(listing_path.read_text(encoding="utf-8"))
    chosen, seen = [], set()
    for entry in file_entries(listing):
        name = str(entry.get("filename", ""))
        lowered = name.lower()
        url = (entry.get("content_details") or {}).get("download_url") or entry.get("download_url")
        # Raw (non-augmented) cashew images only: the classes we need are cashew anthracnose and leaf miner.
        if url and "cashew" in lowered and "augment" not in lowered and name not in seen:
            seen.add(name)
            chosen.append({"filename": name, "size": entry.get("size"), "download_url": url})
    total = sum(int(item["size"] or 0) for item in chosen)
    if not chosen:
        print("No raw cashew archive found in the Ghana listing; skipping that dataset (see listing.json).")
        return False
    if total > MAX_GHANA_BYTES:
        print(f"Ghana cashew files total {total / 1e9:.1f} GB (> limit); skipping.")
        return False
    (GHANA / "selected_files.json").write_text(json.dumps({"doi": "10.17632/bwh3zbpkpv", "files": chosen}, indent=2), encoding="utf-8")
    print(f"Selected {len(chosen)} Ghana cashew file(s), {total / 1e6:,.0f} MB")
    return True


def main() -> None:
    run("scripts/v3/fetch_external.py")
    if select_ghana():
        try:
            run("scripts/v3/fetch_external.py", "--ghana")
        except subprocess.CalledProcessError:
            print("Ghana download failed; continuing without it.")
    run("scripts/v3/build_v3_dataset.py")
    run("scripts/v3/train_v3.py")
    comparison = json.loads((ROOT / "models/vision/v3/comparison.json").read_text(encoding="utf-8"))
    print("\n=== RESULT")
    for task, result in comparison.items():
        print(f"{task}: deployable={result['deployable']}")


if __name__ == "__main__":
    main()
