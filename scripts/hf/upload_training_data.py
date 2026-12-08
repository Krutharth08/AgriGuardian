"""Upload what the v4 GPU training run needs to a PRIVATE Hugging Face dataset repo.

Uploads only: the v4 training dataset (resized cache + split CSVs + classes), the v2 condition class list,
the v4 model code and training script, and the current v4 evaluation (for the production comparison).
No .env, no secrets, no raw photos, no user uploads.
Run with Upload_Training_To_HuggingFace.bat (uses the project .venv).
"""
import sys
from pathlib import Path

from huggingface_hub import HfApi
from huggingface_hub.utils import HfHubHTTPError

ROOT = Path(__file__).resolve().parents[2]
api = HfApi()
try:
    user = api.whoami()["name"]
except Exception:
    print("Not signed in to Hugging Face. Run:  .venv\\Scripts\\hf.exe auth login   (paste a WRITE token from https://huggingface.co/settings/tokens)")
    sys.exit(2)

repo = f"{user}/agriguardian-training"
api.create_repo(repo, repo_type="dataset", private=True, exist_ok=True)
info = api.repo_info(repo, repo_type="dataset")
if not info.private:
    print(f"Refusing to upload: {repo} is public. Make it private first.")
    sys.exit(3)
print(f"Uploading to private dataset {repo} ...")
patterns = [
    "datasets/processed/agri_guardian_v4/*.csv",
    "datasets/processed/agri_guardian_v4/*.json",
    "datasets/processed/agri_guardian_v4/cache_288/**",
    "datasets/processed/agri_guardian_v2/condition_classifier/train.csv",
    "models/vision/v4/model.py",
    "models/vision/v4/evaluation.json",
    "scripts/v4/train_v4.py",
]
try:
    api.upload_large_folder(repo_id=repo, repo_type="dataset", folder_path=str(ROOT), allow_patterns=patterns, private=True)
except HfHubHTTPError as error:
    print(f"Upload failed: {error}")
    sys.exit(1)
print(f"Done: https://huggingface.co/datasets/{repo}")
