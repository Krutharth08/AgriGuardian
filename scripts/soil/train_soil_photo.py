"""Soil-type photo classifier for AgriGuardian (trained on the laptop GPU).

Data: Original-Dataset of Phantom-fs/Soil-Classification-Dataset (Sheth et al., Engineering Applications of AI, 2025),
      licence CC BY-NC 4.0. Only the 1,189 original photos are used; the CycleGAN-generated (synthetic) images are NOT.
Classes follow the app's soil types: alluvial, black, red_yellow (Red + Yellow, as NCERT groups them), laterite,
      arid, plus mountain (not offered in the app; a "mountain" prediction is shown as "not sure").
Honesty rules: exact and near-duplicate photos are grouped so a group is never split across train/val/test;
      the test set is used once, at the end; confidence is calibrated on validation (temperature scaling) and an
      abstain threshold is chosen on validation, never on test.
"""
import argparse, collections, hashlib, json, math, os, random, time
from pathlib import Path

import numpy as np
import torch, torch.nn as nn, torch.nn.functional as F
from PIL import Image, ImageOps
from torch.utils.data import DataLoader, Dataset
from torchvision import models, transforms

FOLDER_TO_CLASS = {"Alluvial_Soil": "alluvial", "Black_Soil": "black", "Red_Soil": "red_yellow", "Yellow_Soil": "red_yellow",
                   "Laterite_Soil": "laterite", "Arid_Soil": "arid", "Mountain_Soil": "mountain"}
CLASSES = ["alluvial", "arid", "black", "laterite", "mountain", "red_yellow"]
SEED = 20261223


def dhash(path, size=8):
    img = ImageOps.exif_transpose(Image.open(path)).convert("L").resize((size + 1, size), Image.BILINEAR)
    a = np.asarray(img, dtype=np.int16)
    return int("".join("1" if x else "0" for x in (a[:, 1:] > a[:, :-1]).flatten()), 2)


def load_items(root):
    items = []
    for folder, cls in FOLDER_TO_CLASS.items():
        for f in sorted((root / folder).iterdir()):
            if f.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                continue
            try:
                with Image.open(f) as im:
                    im.verify()
            except Exception:
                print("skip unreadable", f.name); continue
            items.append({"path": str(f), "cls": cls, "md5": hashlib.md5(f.read_bytes()).hexdigest(), "dh": dhash(f)})
    return items


def group_duplicates(items, max_bits=6):
    """Union-find over exact (md5) and near (dHash within max_bits) duplicates."""
    parent = list(range(len(items)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    def union(a, b):
        parent[find(a)] = find(b)
    by_md5 = {}
    for i, it in enumerate(items):
        if it["md5"] in by_md5: union(i, by_md5[it["md5"]])
        else: by_md5[it["md5"]] = i
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if bin(items[i]["dh"] ^ items[j]["dh"]).count("1") <= max_bits:
                union(i, j)
    groups = collections.defaultdict(list)
    for i in range(len(items)):
        groups[find(i)].append(i)
    return list(groups.values())


def split_groups(items, groups, rng, fractions=(0.70, 0.15, 0.15)):
    """Per class, assign whole groups to train/val/test. Groups with conflicting labels are dropped."""
    out = {"train": [], "val": [], "test": []}
    dropped = 0
    by_cls = collections.defaultdict(list)
    for g in groups:
        labels = {items[i]["cls"] for i in g}
        if len(labels) > 1:
            dropped += len(g); continue
        # keep one photo per exact-duplicate set; keep distinct near-duplicates together in the same split
        seen, keep = set(), []
        for i in g:
            if items[i]["md5"] not in seen:
                seen.add(items[i]["md5"]); keep.append(i)
        by_cls[labels.pop()].append(keep)
    for cls, gs in by_cls.items():
        rng.shuffle(gs)
        n = sum(len(g) for g in gs)
        acc = {"test": [], "val": [], "train": []}
        for g in gs:
            t = sum(len(x) for x in acc["test"]); v = sum(len(x) for x in acc["val"])
            if t < fractions[2] * n: acc["test"].append(g)
            elif v < fractions[1] * n: acc["val"].append(g)
            else: acc["train"].append(g)
        for k in acc:
            out[k] += [i for g in acc[k] for i in g]
    return out, dropped


class Photos(Dataset):
    def __init__(self, items, idx, tf):
        self.items, self.idx, self.tf = items, idx, tf
    def __len__(self):
        return len(self.idx)
    def __getitem__(self, k):
        it = self.items[self.idx[k]]
        img = ImageOps.exif_transpose(Image.open(it["path"])).convert("RGB")
        return self.tf(img), CLASSES.index(it["cls"])


def build_model(arch):
    if arch == "convnext_tiny":
        m = models.convnext_tiny(weights=models.ConvNeXt_Tiny_Weights.IMAGENET1K_V1)
        m.classifier[2] = nn.Linear(m.classifier[2].in_features, len(CLASSES))
    elif arch == "efficientnet_v2_s":
        m = models.efficientnet_v2_s(weights=models.EfficientNet_V2_S_Weights.IMAGENET1K_V1)
        m.classifier[1] = nn.Linear(m.classifier[1].in_features, len(CLASSES))
    else:
        raise SystemExit(f"unknown arch {arch}")
    return m


@torch.no_grad()
def logits_of(model, loader, device, tta=True):
    model.eval(); outs, ys = [], []
    for x, y in loader:
        x = x.to(device, non_blocking=True)
        with torch.autocast(device_type=device.type, enabled=device.type == "cuda"):
            z = model(x).float()
            if tta:
                z = (z + model(torch.flip(x, dims=[3])).float()) / 2
        outs.append(z.cpu()); ys.append(y)
    return torch.cat(outs), torch.cat(ys)


def metrics(logits, y, temperature=1.0, threshold=0.0):
    p = F.softmax(logits / temperature, dim=1)
    conf, pred = p.max(1)
    acc = (pred == y).float().mean().item()
    per_cls = {}
    f1s = []
    for c in range(len(CLASSES)):
        tp = ((pred == c) & (y == c)).sum().item(); fp = ((pred == c) & (y != c)).sum().item(); fn = ((pred != c) & (y == c)).sum().item()
        rec = tp / (tp + fn) if tp + fn else float("nan"); prec = tp / (tp + fp) if tp + fp else float("nan")
        f1 = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else float("nan")
        per_cls[CLASSES[c]] = {"n": int((y == c).sum()), "recall": round(rec, 3), "precision": round(prec, 3)}
        if not math.isnan(f1): f1s.append(f1)
    answered = conf >= threshold
    sel_acc = (pred[answered] == y[answered]).float().mean().item() if answered.any() else float("nan")
    cm = torch.zeros(len(CLASSES), len(CLASSES), dtype=torch.int64)
    for t, q in zip(y, pred): cm[t, q] += 1
    # expected calibration error, 10 bins
    ece, bins = 0.0, torch.linspace(0, 1, 11)
    for lo, hi in zip(bins[:-1], bins[1:]):
        m = (conf > lo) & (conf <= hi)
        if m.any(): ece += m.float().mean().item() * abs((pred[m] == y[m]).float().mean().item() - conf[m].mean().item())
    return {"accuracy": round(acc, 4), "macro_f1": round(float(np.mean(f1s)), 4), "per_class": per_cls,
            "answered_fraction": round(answered.float().mean().item(), 3), "accuracy_when_answered": round(sel_acc, 4),
            "ece": round(ece, 4), "confusion_rows_true_cols_pred": cm.tolist()}


def fit_temperature(logits, y):
    t = torch.ones(1, requires_grad=True)
    opt = torch.optim.LBFGS([t], lr=0.05, max_iter=200)
    def closure():
        opt.zero_grad(); loss = F.cross_entropy(logits / t.clamp(min=0.05), y); loss.backward(); return loss
    opt.step(closure)
    return float(t.clamp(min=0.05).item())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--arch", default="convnext_tiny")
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--size", type=int, default=224)
    ap.add_argument("--target-precision", type=float, default=0.90)
    args = ap.parse_args()
    random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print("device:", device, torch.cuda.get_device_name(0) if device.type == "cuda" else "", flush=True)

    items = load_items(Path(args.data))
    groups = group_duplicates(items)
    split, dropped = split_groups(items, groups, random.Random(SEED))
    counts = {k: collections.Counter(items[i]["cls"] for i in v) for k, v in split.items()}
    print("photos", len(items), "groups", len(groups), "dropped (conflicting labels)", dropped, flush=True)
    for k, v in counts.items(): print(" ", k, dict(sorted(v.items())), flush=True)
    assert not (set(split["train"]) & set(split["test"])) and not (set(split["val"]) & set(split["test"]))

    norm = transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])
    train_tf = transforms.Compose([transforms.RandomResizedCrop(args.size, scale=(0.35, 1.0)), transforms.RandomHorizontalFlip(),
                                   transforms.RandomVerticalFlip(), transforms.RandomRotation(20),
                                   transforms.ColorJitter(0.25, 0.25, 0.10, 0.02), transforms.ToTensor(), norm])
    eval_tf = transforms.Compose([transforms.Resize(int(args.size * 1.14)), transforms.CenterCrop(args.size), transforms.ToTensor(), norm])
    workers = 0 if os.name == "nt" else 4
    tl = DataLoader(Photos(items, split["train"], train_tf), batch_size=args.batch, shuffle=True, num_workers=workers, pin_memory=True, drop_last=True)
    vl = DataLoader(Photos(items, split["val"], eval_tf), batch_size=args.batch, num_workers=workers, pin_memory=True)
    sl = DataLoader(Photos(items, split["test"], eval_tf), batch_size=args.batch, num_workers=workers, pin_memory=True)

    model = build_model(args.arch).to(device)
    n_tr = collections.Counter(items[i]["cls"] for i in split["train"])
    weights = torch.tensor([len(split["train"]) / (len(CLASSES) * n_tr[c]) for c in CLASSES], dtype=torch.float32, device=device)
    loss_fn = nn.CrossEntropyLoss(weight=weights, label_smoothing=0.1)
    opt = torch.optim.AdamW(model.parameters(), lr=2e-4, weight_decay=0.05)
    steps = args.epochs * len(tl)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=2e-4, total_steps=steps, pct_start=0.1)
    scaler = torch.amp.GradScaler("cuda", enabled=device.type == "cuda")

    best, best_epoch, patience, history = -1.0, -1, 10, []
    for epoch in range(1, args.epochs + 1):
        model.train(); t0 = time.time(); total = 0.0
        for x, y in tl:
            x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
            opt.zero_grad(set_to_none=True)
            with torch.autocast(device_type=device.type, enabled=device.type == "cuda"):
                loss = loss_fn(model(x), y)
            scaler.scale(loss).backward(); scaler.step(opt); scaler.update(); sched.step()
            total += loss.item()
        vlog, vy = logits_of(model, vl, device)
        vm = metrics(vlog, vy)
        history.append({"epoch": epoch, "train_loss": round(total / len(tl), 4), "val_acc": vm["accuracy"], "val_macro_f1": vm["macro_f1"]})
        print(f"epoch {epoch:2d} loss {total/len(tl):.3f} val_acc {vm['accuracy']:.3f} val_macroF1 {vm['macro_f1']:.3f} ({time.time()-t0:.0f}s)", flush=True)
        if vm["macro_f1"] > best:
            best, best_epoch = vm["macro_f1"], epoch
            torch.save(model.state_dict(), out / "best_weights.pt")
        elif epoch - best_epoch >= patience:
            print("early stop", flush=True); break

    model.load_state_dict(torch.load(out / "best_weights.pt", map_location=device))
    vlog, vy = logits_of(model, vl, device)
    T = fit_temperature(vlog, vy)
    # abstain threshold: lowest confidence whose answered validation precision reaches the target
    p = F.softmax(vlog / T, 1); conf, pred = p.max(1)
    threshold = 0.99
    for th in np.arange(0.30, 0.99, 0.01):
        m = conf >= th
        if m.sum() >= 10 and (pred[m] == vy[m]).float().mean().item() >= args.target_precision:
            threshold = float(round(th, 2)); break
    slog, sy = logits_of(model, sl, device)
    report = {
        "dataset": "Phantom-fs/Soil-Classification-Dataset, Original-Dataset only (no CycleGAN images); CC BY-NC 4.0",
        "classes": CLASSES, "arch": args.arch, "device": str(device), "best_epoch": best_epoch,
        "split_counts": {k: dict(v) for k, v in counts.items()}, "dropped_conflicting": dropped,
        "temperature": round(T, 4), "abstain_threshold": threshold,
        "validation": metrics(vlog, vy, T, threshold),
        "test_once": metrics(slog, sy, T, threshold),
        "history": history,
    }
    torch.save({"state_dict": model.state_dict(), "classes": CLASSES, "arch": args.arch, "temperature": T,
                "abstain_threshold": threshold, "image_size": args.size}, out / "agriguardian_soil_type.pth")
    (out / "report.json").write_text(json.dumps(report, indent=1))
    t = report["test_once"]
    print("\n=== TEST (used once) ===", flush=True)
    print(f"accuracy {t['accuracy']:.3f}  macro-F1 {t['macro_f1']:.3f}  ECE {t['ece']:.3f}", flush=True)
    print(f"answers {t['answered_fraction']*100:.0f}% of photos at threshold {threshold}; accuracy when it answers {t['accuracy_when_answered']:.3f}", flush=True)
    for c, v in t["per_class"].items(): print(f"  {c:11s} n={v['n']:3d} recall {v['recall']} precision {v['precision']}", flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
