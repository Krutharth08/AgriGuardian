"""Compare v4 (live) and v4.1 (candidate) on the SAME test rows: frozen field test, the old external test rows,
and the new Crop Diseases test rows (per crop). Test rows were never used for training or checkpoint selection."""
import json, os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("AGRIGUARDIAN_V4_DATA", str(ROOT / "datasets/processed/agri_guardian_v4_1"))
os.environ.setdefault("AGRIGUARDIAN_V4_CACHE", str(ROOT / "datasets/processed/agri_guardian_v4/cache_288"))
os.environ.setdefault("AGRIGUARDIAN_V4_OUT", str(ROOT / "models/vision/v4_1/compare"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import torch, pandas as pd  # noqa: E402
from torch.utils.data import DataLoader  # noqa: E402
import train_v4 as t  # noqa: E402

NEW = "CropDiseases-Kaggle (licence unverified)"
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
classes = json.loads((t.DATA / "classes.json").read_text(encoding="utf-8"))


def scores(model, frame):
    if len(frame) == 0:
        return None
    col = t.collect(model, DataLoader(t.Rows(frame.reset_index(drop=True), classes, t.v4.eval_transform(), False), batch_size=96, num_workers=0), device)
    s = t.head_scores(col, classes)
    pick = lambda d: None if d is None else {k: round(d[k], 4) for k in ("accuracy", "macro_f1", "n")}
    return {"crop": pick(s["crop"]), "health": pick(s["health"]), "condition": pick(s["condition"])}


out = {}
for name, path in (("v4_live", ROOT / "models/vision/v4/agriguardian_v4.pth"), ("v4_1_candidate", ROOT / "models/vision/v4_1/agriguardian_v4_candidate.pth")):
    model, _ = t.v4.load(path, device)
    frozen, ext = t.read("test_v2_frozen"), t.read("test_external")
    res = {"frozen_field_test": scores(model, frozen), "old_external_test": scores(model, ext[ext.source != NEW])}
    new = ext[ext.source == NEW]
    res["new_photos_all"] = scores(model, new)
    for crop in ("Wheat", "Sugarcane", "Potato", "Maize", "Rice"):
        res[f"new_photos_{crop}"] = scores(model, new[new.crop == crop])
    out[name] = res
    print(name, json.dumps(res), flush=True)
Path(os.environ["AGRIGUARDIAN_V4_OUT"]).mkdir(parents=True, exist_ok=True)
(Path(os.environ["AGRIGUARDIAN_V4_OUT"]) / "comparison.json").write_text(json.dumps(out, indent=1))
print("COMPARE_DONE")
