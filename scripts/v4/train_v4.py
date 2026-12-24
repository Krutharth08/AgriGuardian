"""Train AgriGuardian v4 (BioCLIP encoder + crop / health / condition heads) and compare with production.

    .\\.venv\\Scripts\\python.exe scripts\\v4\\train_v4.py                # train + evaluate
    .\\.venv\\Scripts\\python.exe scripts\\v4\\train_v4.py --evaluate-only
    .\\.venv\\Scripts\\python.exe scripts\\v4\\train_v4.py --init models/vision/v4/agriguardian_v4.pth --extra feedback.csv
                                                                          # continue training (learning loop)

Pre-registered release rules (fixed before training; tests are used once, never for selection):
- crop head: accuracy >= 0.85 and Macro F1 >= 0.75 on the frozen field-photo test (rows with a named
  crop), and accuracy >= 0.85 on the external test.
- health head: Macro F1 higher than the production Health Gate on BOTH test_v2_frozen and test_external.
- condition head: Macro F1 over the 24 V2 classes (predictions restricted to them) higher than the
  production condition classifier on BOTH test sets.
A head that fails its rule is saved but not switched on. Checkpoint selection uses validation only.
Outputs: models/vision/v4/ (agriguardian_v4.pth, evaluation.json, per-split reports, train_log.txt).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
from PIL import Image
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, precision_recall_fscore_support
from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from models.vision.v4 import model as v4  # noqa: E402

DATA = Path(os.environ.get("AGRIGUARDIAN_V4_DATA", ROOT / "datasets" / "processed" / "agri_guardian_v4"))
CACHE = Path(os.environ.get("AGRIGUARDIAN_V4_CACHE", DATA / "cache_288"))
# Cloud GPU runs (Hugging Face Jobs) do not carry the raw photos or production checkpoints: they reuse the
# production scores measured on the same frozen test rows (JSON {split: {"health": ..., "condition": ...}}).
PRODUCTION_SCORES = os.environ.get("AGRIGUARDIAN_V4_PRODUCTION_SCORES")
OUT = Path(os.environ.get("AGRIGUARDIAN_V4_OUT", ROOT / "models" / "vision" / "v4"))
LOG = OUT / "train_log.txt"
PROD_HEALTH = ROOT / "models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth"
PROD_CONDITION = ROOT / "models/vision/v2_1/D/convnext_tiny/best.pth"
SEED = 42
WORKERS = int(os.environ.get("AGRIGUARDIAN_V4_WORKERS", "6"))
# Thermal relief for laptops: pause between epochs (seconds) and after each training step (seconds).
COOLDOWN = float(os.environ.get("AGRIGUARDIAN_V4_COOLDOWN", "0"))
STEP_PAUSE = float(os.environ.get("AGRIGUARDIAN_V4_STEP_PAUSE", "0"))
RECIPE = {"epochs": 12, "patience": 4, "batch_size": 48, "lr_backbone": 2e-5, "lr_heads": 1e-3, "weight_decay": 0.05,
          "label_smoothing": 0.1, "samples_per_epoch": 24000, "field_boost": 3.0, "condition_weight": 1.5,
          "warmup_epochs": 1}
FINETUNE_RECIPE = {"epochs": 4, "patience": 2, "lr_backbone": 5e-6, "lr_heads": 2e-4, "warmup_epochs": 0,
                   "samples_per_epoch": 12000}
RELEASE = {"crop_accuracy": 0.85, "crop_macro_f1": 0.75, "crop_external_accuracy": 0.85}


def log(message: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}"
    print(line, flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def seed_everything() -> None:
    random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(SEED)


def full_path(relative: str) -> Path:
    path = Path(str(relative).replace("\\", "/"))
    return path if path.is_absolute() else ROOT / path


def cache_path(sha: str) -> Path:
    return CACHE / sha[:2] / f"{sha}.jpg"


def build_cache(frame: pd.DataFrame) -> None:
    """Resize once (shorter side 288, JPEG q95) so epochs are not bound by decoding large photos."""
    todo = [(r.sha256, r.image_path) for r in frame.drop_duplicates("sha256").itertuples() if not cache_path(r.sha256).is_file()]
    if not todo:
        return
    log(f"Caching {len(todo)} resized images (one-time)")

    def work(item):
        sha, rel = item
        target = cache_path(sha)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with Image.open(full_path(rel)) as image:
                image = image.convert("RGB")
                w, h = image.size
                scale = 288 / min(w, h)
                if scale < 1:
                    image = image.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.BICUBIC)
                tmp = target.with_suffix(".tmp.jpg")
                image.save(tmp, format="JPEG", quality=95)
            tmp.replace(target)
            return True
        except Exception:
            return False

    bad = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for index, ok in enumerate(pool.map(work, todo), 1):
            bad += 0 if ok else 1
            if index % 2000 == 0:
                log(f"  cached {index}/{len(todo)}")
    if bad:
        log(f"  {bad} images could not be read and are skipped")


class Rows(Dataset):
    def __init__(self, frame: pd.DataFrame, classes: dict, transform, cached: bool):
        crop_ix = {c: i for i, c in enumerate(classes["crop"])}
        cond_ix = {c: i for i, c in enumerate(classes["condition"])}
        health_ix = {"Healthy": 0, "Unhealthy": 1}
        self.items = []
        for r in frame.itertuples():
            self.items.append((r.sha256, r.image_path, crop_ix.get(str(r.crop), -1) if str(r.crop) else -1,
                               health_ix.get(str(r.health_label), -1), cond_ix.get(str(r.condition), -1)))
        self.transform, self.cached = transform, cached

    def __len__(self):
        return len(self.items)

    def __getitem__(self, index):
        sha, rel, crop, health, cond = self.items[index]
        path = cache_path(sha) if self.cached and cache_path(sha).is_file() else full_path(rel)
        try:
            with Image.open(path) as image:
                tensor = self.transform(image.convert("RGB"))
        except Exception:
            tensor = torch.zeros(3, v4.IMAGE_SIZE, v4.IMAGE_SIZE)
            crop = health = cond = -1
        return tensor, torch.tensor([crop, health, cond])


def read(split: str) -> pd.DataFrame:
    frame = pd.read_csv(DATA / f"{split}.csv", dtype=str).fillna("")
    return frame


def sample_weights(frame: pd.DataFrame, field_boost: float) -> torch.Tensor:
    key = frame.origin + "|" + frame.condition.where(frame.condition != "", frame.health_label.where(frame.health_label != "", frame.crop))
    counts = key.map(key.value_counts())
    weights = 1.0 / np.sqrt(counts.to_numpy(dtype=float))
    weights = weights * np.where(frame.origin == "field", field_boost, 1.0)
    return torch.tensor(weights, dtype=torch.double)


def metrics(y_true, y_pred, labels) -> dict:
    p, r, f1, _ = precision_recall_fscore_support(y_true, y_pred, labels=labels, average="macro", zero_division=0)
    return {"accuracy": float(accuracy_score(y_true, y_pred)) if len(y_true) else None, "macro_precision": float(p),
            "macro_recall": float(r), "macro_f1": float(f1), "n": len(y_true)}


def present(y_true, labels):
    """Macro F1 over the classes that actually occur in this split (absent classes would only add zeros)."""
    seen = set(y_true)
    return [label for label in labels if label in seen]


@torch.inference_mode()
def collect(model, loader, device) -> dict:
    model.eval()
    out = {"crop": [], "health": [], "condition": [], "labels": []}
    for images, labels in loader:
        with torch.autocast(device_type=device.type, dtype=torch.bfloat16, enabled=device.type == "cuda"):
            logits = model(images.to(device, non_blocking=True))
        for key in ("crop", "health", "condition"):
            out[key].append(logits[key].float().cpu())
        out["labels"].append(labels)
    return {k: torch.cat(v) for k, v in out.items()}


def head_scores(collected: dict, classes: dict, restrict_conditions: list[int] | None = None) -> dict:
    labels = collected["labels"]
    result = {}
    for col, key, names in ((0, "crop", classes["crop"]), (1, "health", ["Healthy", "Unhealthy"]), (2, "condition", classes["condition"])):
        mask = labels[:, col] >= 0
        if not mask.any():
            result[key] = None
            continue
        logits = collected[key][mask]
        if key == "condition" and restrict_conditions is not None:
            blocked = torch.full_like(logits, float("-inf"))
            blocked[:, restrict_conditions] = logits[:, restrict_conditions]
            logits = blocked
        truth = labels[mask, col].tolist()
        pred = logits.argmax(1).tolist()
        result[key] = {**metrics(truth, pred, present(truth, list(range(len(names))))), "truth": truth, "pred": pred,
                       "names": names}
    return result


def strip(score):
    return None if score is None else {k: v for k, v in score.items() if k not in ("truth", "pred", "names")}


def write_reports(tag: str, score: dict) -> None:
    if score is None:
        return
    labels = sorted(set(score["truth"]) | set(score["pred"]))
    names = [score["names"][i] for i in labels]
    report = classification_report(score["truth"], score["pred"], labels=labels, target_names=names, output_dict=True, zero_division=0)
    pd.DataFrame(report).T.to_csv(OUT / f"{tag}_classification_report.csv")
    pd.DataFrame(confusion_matrix(score["truth"], score["pred"], labels=labels), index=names, columns=names).to_csv(
        OUT / f"{tag}_confusion_matrix.csv")


def fit_temperature(logits: torch.Tensor, truth: torch.Tensor) -> float:
    """Temperature scaling on validation so the reported confidence means something."""
    if len(truth) < 20:
        return 1.0
    log_t = torch.zeros(1, requires_grad=True)
    optimizer = torch.optim.LBFGS([log_t], lr=0.1, max_iter=50)

    def closure():
        optimizer.zero_grad()
        loss = F.cross_entropy(logits / log_t.exp(), truth)
        loss.backward()
        return loss
    optimizer.step(closure)
    return float(log_t.exp().clamp(0.5, 5.0))


def threshold_for(logits: torch.Tensor, truth: torch.Tensor, temperature: float, target: float = 0.90) -> float:
    """Smallest confidence at which validation accuracy among accepted answers reaches `target`."""
    probs = F.softmax(logits / temperature, dim=1)
    conf, pred = probs.max(1)
    correct = (pred == truth).float()
    order = torch.argsort(conf, descending=True)
    conf, correct = conf[order], correct[order]
    cumulative = torch.cumsum(correct, 0) / torch.arange(1, len(correct) + 1)
    ok = (cumulative >= target).nonzero()
    if len(ok) == 0:
        return 0.9
    return float(max(0.3, min(0.95, conf[ok[-1, 0]].item())))


def train(args, device) -> Path:
    classes = json.loads((DATA / "classes.json").read_text(encoding="utf-8"))
    train_df, val_df = read("train"), read("validation")
    recipe = dict(RECIPE)
    if args.extra:
        extra = pd.read_csv(args.extra, dtype=str).fillna("")
        extra["origin"] = "field"  # reviewed app photos are real farmer photos
        train_df = pd.concat([train_df, extra.reindex(columns=train_df.columns, fill_value="")], ignore_index=True)
        log(f"Added {len(extra)} reviewed feedback rows from {args.extra}")
    if args.init:
        recipe.update(FINETUNE_RECIPE)
    build_cache(pd.concat([train_df, val_df]))
    seed_everything()
    train_set = Rows(train_df, classes, v4.train_transform(), True)
    val_set = Rows(val_df, classes, v4.eval_transform(), True)
    sampler = WeightedRandomSampler(sample_weights(train_df, recipe["field_boost"]), recipe["samples_per_epoch"], replacement=True)
    loaders = [DataLoader(train_set, batch_size=recipe["batch_size"], sampler=sampler, num_workers=WORKERS,
                          pin_memory=device.type == "cuda", persistent_workers=WORKERS > 0, drop_last=True),
               DataLoader(val_set, batch_size=min(96, RECIPE["batch_size"] * 2), shuffle=False, num_workers=WORKERS, pin_memory=device.type == "cuda",
                          persistent_workers=WORKERS > 0)]
    start_epoch, resumed = 1, None
    if args.init:
        model, checkpoint = v4.load(full_path(args.init), device)
        heads = ("crop", "health", "condition")
        if any(checkpoint["classes"].get(k) != classes.get(k) for k in heads):
            raise SystemExit("--init checkpoint classes differ from the dataset classes")
        if checkpoint["classes"] != classes:
            log("crop-condition pairs updated from the dataset (head classes unchanged)")
        model.train()
    elif args.resume:
        # Continue an interrupted full run from its best saved epoch (weights only; optimizer state restarts).
        source = OUT / "agriguardian_v4.pth"
        model, checkpoint = v4.load(source, device)
        if checkpoint["classes"] != classes:
            raise SystemExit("saved checkpoint classes differ from the dataset classes; cannot resume")
        resumed = checkpoint["meta"]
        start_epoch = int(resumed["epoch"]) + 1
        backup = OUT / f"agriguardian_v4_epoch{resumed['epoch']:02d}_backup.pth"
        if not backup.exists():
            shutil.copy2(source, backup)
        recipe["warmup_epochs"] = 0
        model.float().train()
    else:
        model, _ = v4.build(len(classes["crop"]), len(classes["condition"]), pretrained=not args.no_pretrained)
        model.to(device)
    heads = [p for n, p in model.named_parameters() if not n.startswith("visual.")]
    backbone = [p for n, p in model.named_parameters() if n.startswith("visual.")]
    optimizer = torch.optim.AdamW([{"params": backbone, "lr": recipe["lr_backbone"]}, {"params": heads, "lr": recipe["lr_heads"]}],
                                  weight_decay=recipe["weight_decay"])
    steps_per_epoch = len(loaders[0])
    total, warm = recipe["epochs"] * steps_per_epoch, recipe["warmup_epochs"] * steps_per_epoch
    scheduler = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda s: (s + 1) / warm if s < warm else 0.5 * (1 + math.cos(math.pi * (s - warm) / max(1, total - warm))))
    ce = nn.CrossEntropyLoss(ignore_index=-1, label_smoothing=recipe["label_smoothing"])
    best, best_epoch, stale = -1.0, 0, 0
    if resumed:
        best, best_epoch = float(resumed["selection"]), int(resumed["epoch"])
        for _ in range((start_epoch - 1) * steps_per_epoch):  # put the cosine schedule where the run left off
            scheduler.step()
        log(f"Resuming after epoch {best_epoch} (selection {best:.4f}); cooldown={COOLDOWN}s step_pause={STEP_PAUSE}s")
    target = OUT / ("agriguardian_v4_candidate.pth" if args.init else "agriguardian_v4.pth")
    log(f"train={len(train_df)} val={len(val_df)} crops={len(classes['crop'])} conditions={len(classes['condition'])} recipe={recipe}")
    for epoch in range(start_epoch, recipe["epochs"] + 1):
        started, running, seen = time.time(), 0.0, 0
        model.train()
        for images, labels in loaders[0]:
            images, labels = images.to(device, non_blocking=True), labels.to(device, non_blocking=True)
            with torch.autocast(device_type=device.type, dtype=torch.bfloat16, enabled=device.type == "cuda"):
                out = model(images)
                loss = torch.zeros((), device=device)
                for col, key, weight in ((0, "crop", 1.0), (1, "health", 1.0), (2, "condition", recipe["condition_weight"])):
                    if (labels[:, col] >= 0).any():
                        loss = loss + weight * ce(out[key].float(), labels[:, col])
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step(); scheduler.step()
            running += float(loss.detach()) * images.size(0); seen += images.size(0)
            if STEP_PAUSE:
                time.sleep(STEP_PAUSE)
        collected = collect(model, loaders[1], device)
        scores = head_scores(collected, classes)
        field_mask = torch.tensor((val_df.origin == "field").to_numpy())
        field_scores = head_scores({k: v[field_mask] for k, v in collected.items()}, classes)
        crop_f1 = (scores["crop"] or {}).get("macro_f1", 0.0)
        cond_f1 = (field_scores["condition"] or {}).get("macro_f1", 0.0)
        health_f1 = (field_scores["health"] or {}).get("macro_f1", 0.0)
        selection = 0.4 * crop_f1 + 0.4 * cond_f1 + 0.2 * health_f1
        log(f"epoch {epoch:02d} loss={running / max(1, seen):.4f} val crop F1={crop_f1:.4f} field condition F1={cond_f1:.4f} "
            f"field health F1={health_f1:.4f} selection={selection:.4f} ({time.time() - started:.0f}s)")
        if selection > best:
            best, best_epoch, stale = selection, epoch, 0
            v4.save(model, target, classes, {"epoch": epoch, "selection": selection, "recipe": recipe,
                                             "trained_at": datetime.now(timezone.utc).isoformat(),
                                             "init": args.init, "extra": args.extra})
        else:
            stale += 1
            if stale >= recipe["patience"]:
                log(f"early stop at epoch {epoch}; best epoch {best_epoch}")
                break
        if COOLDOWN and epoch < recipe["epochs"]:
            time.sleep(COOLDOWN)
    log(f"best validation selection score {best:.4f} at epoch {best_epoch}")
    return target


def production_scores(health_frame: pd.DataFrame, condition_frame: pd.DataFrame, device) -> dict:
    """Score the current production Health Gate and condition classifier on the same rows."""
    sys.path.insert(0, str(ROOT / "scripts" / "v3"))
    import train_v3 as base  # production preprocessing and loaders
    from models.vision.v2_1.inference import V21ConditionClassifier

    result = {}
    health_rows = health_frame[health_frame.health_label != ""].reset_index(drop=True)
    if len(health_rows):
        model, names = base.load_health(PROD_HEALTH, device)
        _, tf = base.transforms_for("health_gate")
        loader = DataLoader(base.ImageFrame(health_rows.assign(health_label=health_rows.health_label), "health_label", names, tf, False),
                            batch_size=32, num_workers=min(WORKERS, 4))
        truth, pred = base.predict(model, loader, device)
        result["health"] = metrics(truth, pred, present(truth, list(range(len(names)))))
    wrapper = V21ConditionClassifier(PROD_CONDITION, device=device)
    cond_rows = condition_frame[condition_frame.condition.isin(wrapper.class_names)].reset_index(drop=True)
    if len(cond_rows):
        _, tf = base.transforms_for("condition_classifier")
        loader = DataLoader(base.ImageFrame(cond_rows, "condition", wrapper.class_names, tf, False), batch_size=32, num_workers=min(WORKERS, 4))
        truth, pred = base.predict(wrapper.model, loader, device)
        result["condition"] = metrics(truth, pred, present(truth, list(range(len(wrapper.class_names)))))
    return result


@torch.inference_mode()
def zero_shot_crop(clip, frame: pd.DataFrame, classes: dict, device) -> dict | None:
    """BioCLIP without any training, on the named crops only: the baseline the crop head must beat."""
    import open_clip
    from sources_v4 import INAT_CROPS
    named = [c for c in classes["crop"] if c in INAT_CROPS]
    rows = frame[frame.crop.isin(named)].reset_index(drop=True)
    if clip is None or rows.empty:
        return None
    tokenizer = open_clip.get_tokenizer(v4.BIOCLIP_HUB)
    prompts = [f"a photo of {INAT_CROPS[c][0].replace('_', ' ')}" for c in named]
    text = clip.encode_text(tokenizer(prompts).to(device)).float()
    text = F.normalize(text, dim=-1)
    loader = DataLoader(Rows(rows, {"crop": named, "condition": []}, v4.eval_transform(), False), batch_size=min(64, RECIPE["batch_size"] * 2), num_workers=min(WORKERS, 4))
    truth, pred = [], []
    clip.eval()
    for images, labels in loader:
        image = F.normalize(clip.encode_image(images.to(device)).float(), dim=-1)
        pred.extend((image @ text.T).argmax(1).cpu().tolist()); truth.extend(labels[:, 0].tolist())
    return metrics(truth, pred, present(truth, list(range(len(named)))))


def evaluate(path: Path, device, tag_prefix: str = "") -> dict:
    classes = json.loads((DATA / "classes.json").read_text(encoding="utf-8"))
    model, checkpoint = v4.load(path, device)
    v2_names = sorted(pd.read_csv(ROOT / "datasets/processed/agri_guardian_v2/condition_classifier/train.csv").condition.unique())
    restrict = [classes["condition"].index(n) for n in v2_names if n in classes["condition"]]
    val = read("validation")
    val_collected = collect(model, DataLoader(Rows(val, classes, v4.eval_transform(), False), batch_size=min(96, RECIPE["batch_size"] * 2), num_workers=min(WORKERS, 4)), device)
    calibration = {}
    for col, key in ((0, "crop"), (1, "health"), (2, "condition")):
        mask = val_collected["labels"][:, col] >= 0
        logits, truth = val_collected[key][mask], val_collected["labels"][mask, col]
        temperature = fit_temperature(logits, truth)
        calibration[key] = {"temperature": temperature, "min_confidence": threshold_for(logits, truth, temperature)}
    results = {"checkpoint": str(path), "calibration": calibration, "classes": classes,
               "release_rules": RELEASE}
    clip = None
    if not tag_prefix:
        try:
            _, clip = v4.build(len(classes["crop"]), len(classes["condition"]), pretrained=True)
            clip = clip.to(device)
        except Exception as error:
            log(f"zero-shot baseline unavailable: {error}")
    for split in ("test_v2_frozen", "test_external"):
        frame = read(split)
        collected = collect(model, DataLoader(Rows(frame, classes, v4.eval_transform(), False), batch_size=min(96, RECIPE["batch_size"] * 2), num_workers=min(WORKERS, 4)), device)
        # On the frozen split, health is scored on the Health Gate benchmark rows and condition on the condition
        # benchmark rows, i.e. exactly the rows each production model was tested on.
        if split == "test_v2_frozen" and "benchmark_health" in frame:
            hmask = torch.tensor(frame.benchmark_health.astype(int).to_numpy() == 1)
            cmask = torch.tensor(frame.benchmark_condition.astype(int).to_numpy() == 1)
        else:
            hmask = cmask = torch.ones(len(frame), dtype=torch.bool)
        health_frame, condition_frame = frame[hmask.numpy()], frame[cmask.numpy()]
        mine = head_scores(collected, classes)
        mine["health"] = head_scores({k: v[hmask] for k, v in collected.items()}, classes)["health"]
        mine_v2 = head_scores({k: v[cmask] for k, v in collected.items()}, classes, restrict_conditions=restrict)
        named = collected["labels"][:, 0] >= 0
        other = classes["crop"].index("Other")
        named &= collected["labels"][:, 0] != other
        crop_named = head_scores({k: v[named] for k, v in collected.items()}, classes)["crop"]
        v2_mask = torch.tensor(frame.condition.isin(v2_names).to_numpy()) & cmask
        cond_v2 = head_scores({k: v[v2_mask] for k, v in collected.items()}, classes, restrict_conditions=restrict)["condition"]
        prod = {}
        if not tag_prefix and PRODUCTION_SCORES:
            prod = json.loads(Path(PRODUCTION_SCORES).read_text(encoding="utf-8")).get(split) or {}
            log(f"[{split}] production scores reused from {PRODUCTION_SCORES}")
        elif not tag_prefix:
            try:
                prod = production_scores(health_frame, condition_frame, device)
            except Exception as error:  # production checkpoints missing (tests) must not lose the v4 results
                log(f"production comparison unavailable: {error}")
        results[split] = {
            "v4": {"crop_all": strip(mine["crop"]), "crop_named_only": strip(crop_named), "health": strip(mine["health"]),
                   "condition_all_classes": strip(mine["condition"]), "condition_v2_classes": strip(cond_v2)},
            "production": prod,
            "bioclip_zero_shot_crop": zero_shot_crop(clip, frame, classes, device) if clip is not None else None,
        }
        for key, score in (("crop", mine["crop"]), ("health", mine["health"]), ("condition", mine_v2["condition"])):
            write_reports(f"{tag_prefix}{split}_{key}", score)
        log(f"[{split}] v4 crop acc={_get(crop_named, 'accuracy')} F1={_get(crop_named, 'macro_f1')} | health F1 v4={_get(mine['health'], 'macro_f1')} "
            f"prod={_get(prod.get('health'), 'macro_f1')} | condition(V2 classes) F1 v4={_get(cond_v2, 'macro_f1')} acc={_get(cond_v2, 'accuracy')} "
            f"prod F1={_get(prod.get('condition'), 'macro_f1')} acc={_get(prod.get('condition'), 'accuracy')}")
    if not tag_prefix:
        frozen, external = results["test_v2_frozen"], results["test_external"]
        crop = frozen["v4"]["crop_named_only"] or {}
        results["release"] = {
            "crop": bool(crop) and crop["accuracy"] >= RELEASE["crop_accuracy"] and crop["macro_f1"] >= RELEASE["crop_macro_f1"]
                    and (external["v4"]["crop_named_only"] or {}).get("accuracy", 0) >= RELEASE["crop_external_accuracy"],
            "health": all((s["v4"]["health"] or {}).get("macro_f1", 0) > (s["production"].get("health") or {}).get("macro_f1", 1)
                          for s in (frozen, external)),
            "condition": all((s["v4"]["condition_v2_classes"] or {}).get("macro_f1", 0) > (s["production"].get("condition") or {}).get("macro_f1", 1)
                             for s in (frozen, external)),
        }
        log(f"release decisions: {results['release']}")
    return results


def _get(score, key):
    return None if not score or score.get(key) is None else round(score[key], 4)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--evaluate-only", action="store_true")
    parser.add_argument("--no-pretrained", action="store_true", help="random init (tests only)")
    parser.add_argument("--init", help="continue from this v4 checkpoint (learning loop)")
    parser.add_argument("--extra", help="CSV of reviewed feedback rows to add to training")
    parser.add_argument("--resume", action="store_true", help="continue an interrupted full training run from its best saved epoch")
    parser.add_argument("--epochs", type=int)
    parser.add_argument("--samples-per-epoch", type=int)
    parser.add_argument("--batch-size", type=int)
    args = parser.parse_args()
    if args.batch_size:
        RECIPE["batch_size"] = args.batch_size
    if args.samples_per_epoch:
        RECIPE["samples_per_epoch"] = FINETUNE_RECIPE["samples_per_epoch"] = args.samples_per_epoch
    if args.epochs:
        RECIPE["epochs"] = FINETUNE_RECIPE["epochs"] = args.epochs
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    log(f"Device: {torch.cuda.get_device_name(0) if device.type == 'cuda' else 'CPU'}; torch {torch.__version__}")
    path = OUT / "agriguardian_v4.pth"
    if not args.evaluate_only:
        path = train(args, device)
    results = evaluate(path, device, tag_prefix="" if not args.init else "candidate_")
    name = "evaluation.json" if not args.init else "candidate_evaluation.json"
    (OUT / name).write_text(json.dumps(results, indent=2), encoding="utf-8")
    log("ALL DONE")


if __name__ == "__main__":
    main()
