"""Hugging Face Jobs entry point: train AgriGuardian v4 on a cloud GPU.

1. Downloads the PRIVATE dataset repo <user>/agriguardian-training (uploaded by Upload_Training_To_HuggingFace.bat).
2. Reuses the production model scores from the last local evaluation (same frozen test rows), because the
   job does not carry the raw photos or production checkpoints.
3. Runs scripts/v4/train_v4.py with longer training (default 20 epochs) on the GPU.
4. Uploads the checkpoint, evaluation.json, reports and log to the PRIVATE model repo <user>/agriguardian-v4-gpu.
The release decision (which heads may be used in the app) is made by train_v4.py's own release gates;
nothing here changes those rules.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

from huggingface_hub import HfApi, snapshot_download

EPOCHS = os.environ.get("AG_EPOCHS", "20")
api = HfApi()
user = api.whoami()["name"]
data_repo = f"{user}/agriguardian-training"
out_repo = f"{user}/agriguardian-v4-gpu"

root = Path(snapshot_download(data_repo, repo_type="dataset", local_dir="/work/agriguardian"))
print("dataset downloaded to", root, flush=True)
# models/ and models/vision/ are plain folders in the repo; make them importable packages here.
for package in ("models", "models/vision", "models/vision/v4"):
    (root / package / "__init__.py").touch(exist_ok=True)

previous = json.loads((root / "models/vision/v4/evaluation.json").read_text(encoding="utf-8"))
production = {split: previous[split]["production"] for split in ("test_v2_frozen", "test_external")}
prod_path = Path("/work/production_scores.json")
prod_path.write_text(json.dumps(production), encoding="utf-8")
(root / "models/vision/v4/evaluation_previous_local.json").write_text(json.dumps(previous), encoding="utf-8")

out = Path("/work/out")
out.mkdir(parents=True, exist_ok=True)
env = dict(os.environ,
           AGRIGUARDIAN_V4_OUT=str(out),
           AGRIGUARDIAN_V4_PRODUCTION_SCORES=str(prod_path),
           AGRIGUARDIAN_V4_WORKERS=os.environ.get("AG_WORKERS", "8"),
           PYTHONUNBUFFERED="1")
cmd = [sys.executable, str(root / "scripts/v4/train_v4.py"), "--epochs", EPOCHS]
print("running", " ".join(cmd), flush=True)
code = subprocess.call(cmd, cwd=str(root), env=env)
print("training exit code", code, flush=True)

api.create_repo(out_repo, repo_type="model", private=True, exist_ok=True)
if not api.repo_info(out_repo, repo_type="model").private:
    raise SystemExit(f"{out_repo} is public; refusing to upload")
api.upload_folder(repo_id=out_repo, repo_type="model", folder_path=str(out),
                  commit_message=f"GPU training run ({EPOCHS} epochs), exit code {code}")
print(f"uploaded results to https://huggingface.co/{out_repo}", flush=True)
sys.exit(code)
