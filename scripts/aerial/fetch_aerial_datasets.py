"""Download and unpack the open UAV datasets for the aerial spot model, with licence gating.

    .\\.venv\\Scripts\\python.exe scripts\\aerial\\fetch_aerial_datasets.py            # default: commercially usable, direct HTTPS
    .\\.venv\\Scripts\\python.exe scripts\\aerial\\fetch_aerial_datasets.py --list     # licence table
    .\\.venv\\Scripts\\python.exe scripts\\aerial\\fetch_aerial_datasets.py --include-research-only   # also print manual steps for research-only sets

Only datasets whose registry entry has `fetch="https"` and `commercial_ok=True` are downloaded by
default. Research-only (non-commercial) or unverified-licence datasets are never downloaded
automatically; with --include-research-only the script prints the official manual access steps and
records the choice, and any model trained with them is marked not releasable.
Resumable: complete downloads/extractions are skipped. Nothing existing is deleted or overwritten.
Output: datasets/raw/aerial/<key>/ (archive, x/ extracted, PROVENANCE.json, COMPLETE).
"""
from __future__ import annotations

import argparse
import sys

from common import RAW, REGISTRY, add_log_file, download, file_hash, log, now, safe_extract, write_json


def fetch_one(key: str) -> bool:
    entry = REGISTRY[key]
    folder = RAW / key
    if (folder / "COMPLETE").is_file():
        log(f"[{key}] already complete")
        return True
    archive = folder / entry["file"]
    download(entry["url"], archive, md5=entry.get("md5"))
    sha = file_hash(archive)
    provenance_file = folder / "PROVENANCE.json"
    if provenance_file.is_file():   # trust-on-first-use for sources without a published checksum
        import json
        previous = json.loads(provenance_file.read_text(encoding="utf-8")).get("archive_sha256")
        if previous and previous != sha:
            raise RuntimeError(f"[{key}] archive changed since first download ({previous[:12]} -> {sha[:12]}); not using it")
    log(f"[{key}] extracting {archive.name}")
    count = safe_extract(archive, folder / "x")
    write_json(provenance_file, {
        "key": key, "title": entry["title"], "url": entry["url"], "licence": entry["licence"],
        "licence_evidence": entry.get("licence_evidence"), "commercial_ok": entry["commercial_ok"],
        "attribution": entry.get("attribution"), "archive": archive.name, "archive_sha256": sha,
        "archive_md5_expected": entry.get("md5"), "downloaded_at": now(), "files_extracted_now": count,
    })
    (folder / "COMPLETE").write_text(now(), encoding="utf-8")
    log(f"[{key}] complete ({count} files written)")
    return True


def print_table() -> None:
    for key, entry in REGISTRY.items():
        print(f"{key:20} default={str(entry['default']):5} commercial_ok={str(entry['commercial_ok']):5} fetch={entry['fetch']:6} licence={entry['licence']}")
        if entry.get("excluded_because"):
            print(f"{'':20} excluded: {entry['excluded_because']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", nargs="*", help="dataset keys to fetch (default: all default datasets)")
    parser.add_argument("--include-research-only", action="store_true", help="also show manual access steps for research-only datasets")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--log", help="extra log file")
    args = parser.parse_args(argv)
    if args.log:
        from pathlib import Path
        add_log_file(Path(args.log))
    if args.list:
        print_table()
        return 0
    keys = args.only or [k for k, e in REGISTRY.items() if e["default"]]
    failures = []
    for key in keys:
        entry = REGISTRY.get(key)
        if entry is None:
            log(f"unknown dataset key {key}")
            failures.append(key)
            continue
        if entry["fetch"] != "https" or not entry["commercial_ok"]:
            if entry.get("research_only") and not args.include_research_only:
                log(f"[{key}] research-only (non-commercial): skipped; pass --include-research-only to see manual steps")
            else:
                log(f"[{key}] not downloaded automatically ({entry['licence']}). Manual source: {entry['url']}")
            continue
        try:
            fetch_one(key)
        except Exception as exc:
            log(f"[{key}] FAILED: {type(exc).__name__}: {exc}")
            failures.append(key)
    if args.include_research_only:
        for key, entry in REGISTRY.items():
            if entry.get("research_only"):
                log(f"[{key}] RESEARCH ONLY - manual: {entry['url']} -> extract into {RAW / key / 'x'} and create a COMPLETE file. "
                    "A model trained with it is never releasable in the app.")
    if failures:
        log(f"fetch finished with failures: {failures}")
        return 1
    log("fetch finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())
