"""Build leakage-free train/val/test manifests for the aerial spot model.

    .\\.venv\\Scripts\\python.exe scripts\\aerial\\build_aerial_manifests.py --detects weed

Rules (fixed before training; documented in docs/ml/aerial_model.md):
- Every source image is converted once to an RGB PNG plus a binary mask PNG
  (0 = no treatment needed, 1 = needs treatment for `detects`, 255 = unlabelled) under
  datasets/processed/aerial/<detects>/ (short, hash-based names for the Windows path limit).
- Mask values are mapped through explicit tables. An unexpected value stops the build instead of being guessed.
- Group = site (one field). TEST is chosen per SITE, so no tile of a test field or flight is in train/val:
  * if the owner's Indian sites exist: the Indian site(s) with the lowest sha256(site) go to test
    (one if there are 1-2 Indian sites, otherwise ~1/3 of them);
  * among the other sites, those with hash bucket < 15 go to test, and if no test site has a known
    GSD, the known-GSD site with the lowest hash is moved to test.
  Validation is drawn from non-test sites by flight hash (bucket < 15), or by image hash when a
  site has a single flight (validation may share a field with training; test never does).
- The test split is FROZEN on first build (split_record.json with the sha256 of test.csv). Later
  builds keep the frozen test images and refuse to change them unless --refreeze is given,
  which writes to a new folder (`--out`).
- Research-only or unverified-licence sources are excluded unless --include-research-only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from common import OWN, PROC, RAW, REGISTRY, ROOT, add_log_file, log, now, write_json

Image.MAX_IMAGE_PIXELS = 120_000_000
FIELDS = ["id", "source", "site", "flight", "split", "image", "mask", "width", "height", "gsd_cm", "country", "indian",
          "commercial_ok", "research_only", "crop", "positive_fraction", "labelled_fraction", "source_file"]


def bucket(text: str) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16) % 100


def to_uint8(array: np.ndarray) -> np.ndarray:
    """uint8 stays as is; other bit depths are stretched per image (2nd-98th percentile)."""
    if array.dtype == np.uint8:
        return array
    a = array.astype(np.float32)
    lo, hi = np.percentile(a, 2), np.percentile(a, 98)
    if hi <= lo:
        hi = lo + 1.0
    return (np.clip((a - lo) / (hi - lo), 0, 1) * 255).round().astype(np.uint8)


def read_band(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        a = np.array(im)
    return a if a.ndim == 2 else a[..., 0]


def map_mask(values: np.ndarray, table: dict[int, int], name: str) -> np.ndarray:
    unknown = set(np.unique(values).tolist()) - set(table)
    if unknown:
        raise ValueError(f"{name}: unmapped mask values {sorted(unknown)[:10]}; update the mapping table, do not guess")
    lut = np.full(256, 255, dtype=np.uint8)
    for k, v in table.items():
        lut[k] = v
    return lut[values.astype(np.uint8)]


# --------------------------------------------------------------------------- adapters
# Each yields dicts: source, site, flight, key, source_file, load_image() -> HxWx3 uint8, load_mask() -> HxW uint8.

WEEDSGALORE_TABLE = {0: 0, 1: 0, 2: 1, 3: 1, 4: 1, 5: 1}   # bg, maize -> 0; amaranth, barnyard grass, quickweed, other weed -> 1
COFLY_TABLE = {0: 0, 1: 1, 2: 1, 3: 1}                     # bg -> 0; johnson grass, purslane, field bindweed -> 1


def adapt_weedsgalore(root: Path):
    for images in sorted(p for p in root.rglob("images") if p.is_dir() and (p.parent / "semantics").is_dir()):
        date = images.parent.name
        for red in sorted(images.glob("*_R.png")):
            stem = red.name[:-len("_R.png")]
            mask = images.parent / "semantics" / f"{stem}.png"
            if not mask.is_file():
                continue
            def load_image(red=red, stem=stem, images=images):
                bands = [read_band(images / f"{stem}_{b}.png") for b in ("R", "G", "B")]
                return to_uint8(np.stack(bands, axis=-1))
            def load_mask(mask=mask):
                return map_mask(read_band(mask), WEEDSGALORE_TABLE, mask.name)
            yield {"source": "weedsgalore", "site": "weedsgalore/maize-field", "flight": date, "key": f"{date}/{stem}",
                   "source_file": str(red.relative_to(root)), "load_image": load_image, "load_mask": load_mask}


def adapt_cofly(root: Path):
    for labels in sorted(p for p in root.rglob("labels_1d") if p.is_dir()):
        images_dir = labels.parent / "images"
        if not images_dir.is_dir():
            continue
        by_stem = {p.stem: p for p in images_dir.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"}}
        for mask in sorted(labels.glob("*.png")):
            image = by_stem.get(mask.stem)
            if image is None:
                continue
            def load_image(image=image):
                with Image.open(image) as im:
                    return np.array(im.convert("RGB"))
            def load_mask(mask=mask):
                return map_mask(read_band(mask), COFLY_TABLE, mask.name)
            yield {"source": "cofly", "site": "cofly/cotton-field", "flight": "all", "key": mask.stem,
                   "source_file": str(image.relative_to(root)), "load_image": load_image, "load_mask": load_mask}


AGRIVISION_POSITIVE = {"crop_stress": ("nutrient_deficiency", "drydown", "storm_damage", "planter_skip", "double_plant", "water"),
                       "weed": ("weed_cluster",)}


def adapt_agriculture_vision(root: Path, detects: str):
    """Research only. 2021 supervised layout: <split>/images/rgb/<field>_<bbox>.jpg, <split>/labels/<class>/*.png,
    <split>/masks/*.png (0 = invalid), <split>/boundaries/*.png (0 = outside field)."""
    positive = AGRIVISION_POSITIVE.get(detects, ())
    for rgb_dir in sorted(p for p in root.rglob("rgb") if p.is_dir() and p.parent.name == "images"):
        split_dir = rgb_dir.parent.parent
        for image in sorted(rgb_dir.glob("*.jpg")):
            field = image.stem.split("_")[0]
            def load_image(image=image):
                with Image.open(image) as im:
                    return np.array(im.convert("RGB"))
            def load_mask(image=image, split_dir=split_dir):
                valid = np.ones((512, 512), bool)
                for extra in ("masks", "boundaries"):
                    path = split_dir / extra / f"{image.stem}.png"
                    if path.is_file():
                        valid &= read_band(path) > 0
                pos = np.zeros(valid.shape, bool)
                for name in positive:
                    path = split_dir / "labels" / name / f"{image.stem}.png"
                    if path.is_file():
                        pos |= read_band(path) > 0
                return np.where(valid, pos.astype(np.uint8), 255).astype(np.uint8)
            yield {"source": "agriculture_vision", "site": f"agriculture_vision/{field}", "flight": field, "key": image.stem,
                   "source_file": str(image.relative_to(root)), "load_image": load_image, "load_mask": load_mask}


def adapt_own(root: Path, detects: str):
    """datasets/aerial_own/<site>/site.json + <site>/<flight>/images/*.jpg|png + <site>/<flight>/masks/<stem>.png (0/1/255)."""
    for site_json in sorted(root.glob("*/site.json")):
        meta = json.loads(site_json.read_text(encoding="utf-8"))
        if meta.get("detects") != detects:
            continue
        site = site_json.parent
        for flight in sorted(p for p in site.iterdir() if p.is_dir() and (p / "images").is_dir() and (p / "masks").is_dir()):
            for image in sorted(q for q in (flight / "images").iterdir() if q.suffix.lower() in {".jpg", ".jpeg", ".png"}):
                mask = flight / "masks" / f"{image.stem}.png"
                if not mask.is_file():
                    continue   # unlabelled frames are simply not used
                def load_image(image=image):
                    with Image.open(image) as im:
                        return np.array(im.convert("RGB"))
                def load_mask(mask=mask):
                    return map_mask(read_band(mask), {0: 0, 1: 1, 255: 255}, mask.name)
                yield {"source": f"own:{site.name}", "site": f"own/{site.name}", "flight": flight.name, "key": f"{flight.name}/{image.stem}",
                       "source_file": str(image.relative_to(root)), "load_image": load_image, "load_mask": load_mask,
                       "own_meta": meta}


def source_meta(source: str, record: dict) -> dict:
    if source.startswith("own:"):
        meta = record["own_meta"]
        return {"gsd_cm": meta.get("gsd_cm"), "country": meta.get("country"), "commercial_ok": bool(meta.get("commercial_ok", True)),
                "research_only": False, "crop": meta.get("crop"), "licence": meta.get("licence", "owner's own data")}
    entry = REGISTRY[source]
    return {"gsd_cm": entry.get("gsd_cm"), "country": entry.get("country"), "commercial_ok": entry["commercial_ok"],
            "research_only": bool(entry.get("research_only")), "crop": entry.get("crop"), "licence": entry["licence"]}


def collect(detects: str, include_research_only: bool, raw: Path = RAW, own: Path = OWN):
    adapters = {"weedsgalore": adapt_weedsgalore, "cofly": adapt_cofly,
                "agriculture_vision": lambda r: adapt_agriculture_vision(r, detects)}
    for key, adapter in adapters.items():
        entry = REGISTRY[key]
        folder = raw / key
        if not (folder / "COMPLETE").is_file():
            continue
        wanted = entry["detects"] == detects or (key == "agriculture_vision" and detects in AGRIVISION_POSITIVE)
        if not wanted:
            continue
        if (entry.get("research_only") or not entry["commercial_ok"]) and not include_research_only:
            log(f"[{key}] present but excluded (licence: {entry['licence']})")
            continue
        found = 0
        for record in adapter(folder / "x"):
            found += 1
            yield record
        log(f"[{key}] {found} labelled images found")
    if own.is_dir():
        yield from adapt_own(own, detects)


# --------------------------------------------------------------------------- splits

def assign_splits(rows: list[dict], frozen_test_ids: set[str] | None = None) -> None:
    sites = sorted({r["site"] for r in rows})
    if frozen_test_ids is not None:
        test_sites = {r["site"] for r in rows if r["id"] in frozen_test_ids}
    else:
        indian = sorted((s for s in sites if any(r["indian"] for r in rows if r["site"] == s)), key=lambda s: hashlib.sha256(s.encode()).hexdigest())
        others = [s for s in sites if s not in indian]
        n_indian_test = 0 if not indian else (1 if len(indian) <= 2 else max(1, round(len(indian) / 3)))
        test_sites = set(indian[:n_indian_test]) | {s for s in others if bucket("site:" + s) < 15}
        known_gsd = sorted((s for s in others if any(r["gsd_cm"] for r in rows if r["site"] == s)),
                           key=lambda s: hashlib.sha256(s.encode()).hexdigest())
        if not any(any(r["gsd_cm"] for r in rows if r["site"] == s) for s in test_sites) and known_gsd and len(sites) > 1:
            test_sites.add(known_gsd[0])
        if not test_sites and len(sites) >= 2:
            # Hash buckets picked no test field. Hold out one whole field so the test is still
            # cross-field (never shares a field with training): the site with the most images.
            counts = {s: sum(1 for r in rows if r["site"] == s) for s in sites}
            test_sites.add(max(sites, key=lambda s: (counts[s], hashlib.sha256(s.encode()).hexdigest())))
        if len(test_sites) == len(sites):   # never leave nothing to train on
            test_sites.discard(sorted(test_sites, key=lambda s: hashlib.sha256(s.encode()).hexdigest())[-1])
    for site in sites:
        members = [r for r in rows if r["site"] == site]
        if site in test_sites:
            for r in members:
                r["split"] = "test" if frozen_test_ids is None or r["id"] in frozen_test_ids else "excluded_new_in_test_site"
            continue
        flights = sorted({r["flight"] for r in members})
        for r in members:
            if len(flights) > 1:
                r["split"] = "val" if bucket("flight:" + site + "/" + r["flight"]) < 15 else "train"
            else:
                r["split"] = "val" if bucket("image:" + r["id"]) < 15 else "train"
        n_val = sum(r["split"] == "val" for r in members)
        if len(flights) > 1 and (n_val == 0 or n_val > 0.35 * len(members)):
            # Too few flights for a balanced flight-level split: fall back to an image-level split
            # (validation may then share flights with training; the test split never does).
            for r in members:
                r["split"] = "val" if bucket("image:" + r["id"]) < 15 else "train"
        if not any(r["split"] == "val" for r in members) and len(members) >= 4:
            pick = min(members, key=lambda r: hashlib.sha256(r["id"].encode()).hexdigest())
            pick["split"] = "val"


def csv_bytes(rows: list[dict]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    for row in sorted(rows, key=lambda r: r["id"]):
        writer.writerow({k: row.get(k) for k in FIELDS})
    return buffer.getvalue().encode("utf-8")


def build(detects: str, out: Path, *, include_research_only: bool = False, refreeze: bool = False,
          raw: Path = RAW, own: Path = OWN) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    (out / "img").mkdir(exist_ok=True)
    (out / "msk").mkdir(exist_ok=True)
    record_file = out / "split_record.json"
    frozen = None
    if record_file.is_file():
        record = json.loads(record_file.read_text(encoding="utf-8"))
        if refreeze:
            raise SystemExit(f"{out} already has a frozen test split; use --refreeze only with a NEW --out folder")
        # A record with an empty test split froze nothing (an earlier build stopped for lack of a
        # test field), so it does not pin the split.
        frozen = set(record["test_ids"]) or None
    rows, seen = [], set()
    for item in collect(detects, include_research_only, raw, own):
        uid = hashlib.sha256(f"{item['source']}|{item['key']}".encode()).hexdigest()[:20]
        if uid in seen:
            continue
        seen.add(uid)
        meta = source_meta(item["source"], item)
        image_path, mask_path = out / "img" / f"{uid}.png", out / "msk" / f"{uid}.png"
        if image_path.is_file() and mask_path.is_file():
            with Image.open(mask_path) as m:
                mask = np.array(m)
            with Image.open(image_path) as im:
                width, height = im.size
        else:
            image = item["load_image"]()
            mask = item["load_mask"]()
            if mask.shape != image.shape[:2]:
                raise ValueError(f"{item['source_file']}: mask {mask.shape} does not match image {image.shape[:2]}")
            Image.fromarray(image).save(image_path.with_suffix(".tmp.png"))
            image_path.with_suffix(".tmp.png").replace(image_path)
            Image.fromarray(mask).save(mask_path.with_suffix(".tmp.png"))
            mask_path.with_suffix(".tmp.png").replace(mask_path)
            height, width = image.shape[:2]
        labelled = mask != 255
        rows.append({"id": uid, "source": item["source"], "site": item["site"], "flight": item["flight"], "split": "",
                     "image": image_path.relative_to(ROOT).as_posix() if ROOT in image_path.parents else str(image_path),
                     "mask": mask_path.relative_to(ROOT).as_posix() if ROOT in mask_path.parents else str(mask_path),
                     "width": width, "height": height, "gsd_cm": meta["gsd_cm"] or "", "country": meta["country"] or "",
                     "indian": meta["country"] == "IN", "commercial_ok": meta["commercial_ok"], "research_only": meta["research_only"],
                     "crop": meta["crop"] or "", "positive_fraction": round(float((mask[labelled] == 1).mean()) if labelled.any() else 0.0, 6),
                     "labelled_fraction": round(float(labelled.mean()), 6), "source_file": item["source_file"]})
    if not rows:
        raise SystemExit(f"no labelled images found for detects={detects}; run fetch_aerial_datasets.py first")
    if frozen is not None:
        missing = frozen - {r["id"] for r in rows}
        if missing:
            raise SystemExit(f"{len(missing)} frozen test images are missing; restore the data or build into a new --out with --refreeze")
    assign_splits(rows, frozen)
    splits = {name: [r for r in rows if r["split"] == name] for name in ("train", "val", "test")}
    for name, members in splits.items():
        (out / f"{name}.csv").write_bytes(csv_bytes(members))
    test_sha = hashlib.sha256(csv_bytes(splits["test"])).hexdigest()
    if frozen is None and splits["test"]:
        write_json(record_file, {"detects": detects, "frozen_at": now(), "test_split_sha256": test_sha,
                                 "test_sites": sorted({r["site"] for r in splits["test"]}),
                                 "test_ids": sorted(r["id"] for r in splits["test"]),
                                 "rules": "see scripts/aerial/build_aerial_manifests.py docstring"})
    elif frozen is not None:
        record = json.loads(record_file.read_text(encoding="utf-8"))
        if record["test_split_sha256"] != test_sha:
            raise SystemExit("test manifest changed although the test split is frozen (source data altered?); investigate before training")
    licences = {}
    for r in rows:
        name = r["source"]
        entry = REGISTRY.get(name, {})
        info = licences.setdefault(name, {"licence": entry.get("licence", "owner's own data"), "commercial_ok": r["commercial_ok"],
                                          "research_only": r["research_only"], "url": entry.get("url"),
                                          "attribution": entry.get("attribution"), "images": {"train": 0, "val": 0, "test": 0}})
        if r["split"] in info["images"]:
            info["images"][r["split"]] += 1
    for info in licences.values():
        info["used_for_training"] = info["images"]["train"] + info["images"]["val"] > 0
    summary = {"detects": detects, "built_at": now(), "counts": {k: len(v) for k, v in splits.items()},
               "test_split_sha256": test_sha, "sites": {s: sorted({r["split"] for r in rows if r["site"] == s}) for s in sorted({r["site"] for r in rows})},
               "dataset_licences": licences}
    write_json(out / "build_summary.json", summary)
    log(f"manifests: {summary['counts']} test_sha256={test_sha[:16]} sites={summary['sites']}")
    if not splits["train"] or not splits["test"]:
        raise SystemExit("need at least one training site and one test site (different fields); add data (e.g. your own labelled footage)")
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--detects", default="weed", choices=["weed", "crop_stress", "disease_symptom"])
    parser.add_argument("--out", type=Path, help="default datasets/processed/aerial/<detects>")
    parser.add_argument("--include-research-only", action="store_true", help="include non-commercial data (model will NOT be releasable)")
    parser.add_argument("--refreeze", action="store_true", help="allow a new frozen test split in a NEW --out folder")
    parser.add_argument("--raw", type=Path, default=RAW, help="downloaded datasets folder")
    parser.add_argument("--own", type=Path, default=OWN, help="your own labelled footage folder")
    parser.add_argument("--log")
    args = parser.parse_args(argv)
    if args.log:
        add_log_file(Path(args.log))
    out = args.out or PROC / args.detects
    if not out.is_absolute():
        out = ROOT / out
    build(args.detects, out, include_research_only=args.include_research_only, refreeze=args.refreeze, raw=args.raw, own=args.own)
    return 0


if __name__ == "__main__":
    sys.exit(main())
