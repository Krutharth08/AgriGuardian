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

def upload_in_batches() -> None:
    """For older huggingface_hub versions without upload_large_folder: one commit per cache sub-folder,
    skipping sub-folders already uploaded, so a broken run can simply be started again."""
    present = set(api.list_repo_files(repo, repo_type="dataset"))
    small = [p for p in patterns if "cache_288" not in p]
    print("uploading CSVs, class lists and training code ...", flush=True)
    api.upload_folder(repo_id=repo, repo_type="dataset", folder_path=str(ROOT), allow_patterns=small,
                      commit_message="training splits and code")
    cache = ROOT / "datasets/processed/agri_guardian_v4/cache_288"
    folders = sorted(path for path in cache.iterdir() if path.is_dir())
    todo = []
    for folder in folders:
        rel = folder.relative_to(ROOT).as_posix()
        local = {f"{rel}/{f.name}" for f in folder.iterdir() if f.is_file()}
        if not (local and local <= present):
            todo.append(rel)
    # Hugging Face limits commits per hour, so many folders go into one commit.
    batch = 32
    for start in range(0, len(todo), batch):
        group = todo[start:start + batch]
        print(f"uploading {len(group)} folders ({start + len(group)}/{len(todo)} remaining folders) ...", flush=True)
        api.upload_folder(repo_id=repo, repo_type="dataset", folder_path=str(ROOT),
                          allow_patterns=[f"{rel}/*" for rel in group],
                          commit_message=f"cache folders {group[0].rsplit('/', 1)[-1]}-{group[-1].rsplit('/', 1)[-1]}")
    print(f"all {len(folders)} cache folders uploaded", flush=True)

try:
    if hasattr(api, "upload_large_folder"):
        api.upload_large_folder(repo_id=repo, repo_type="dataset", folder_path=str(ROOT), allow_patterns=patterns, private=True)
    else:
        upload_in_batches()
except HfHubHTTPError as error:
    print(f"Upload failed: {error}. Run the script again; finished parts are skipped.")
    sys.exit(1)
print(f"Done: https://huggingface.co/datasets/{repo}")
