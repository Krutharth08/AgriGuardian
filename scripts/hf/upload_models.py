"""Publish the AI model checkpoints the live app loads to a PUBLIC Hugging Face model repo.

Why: the Vercel Blob store that held the checkpoints was suspended, so the deployed app could not load its models.
The app now streams them from https://huggingface.co/<user>/agriguardian-models (AGRIGUARDIAN_MODEL_SOURCE=hf)
and refuses any file whose SHA-256 does not match the pin set at deploy time.

Uploads ONLY the three checkpoint files below (model weights). No photos, datasets, .env or user data.
Run from the repository root with the project .venv (Deploy_Vercel_Production.bat does this).
Exit codes: 0 ok, 2 not signed in, 3 a checkpoint is missing, 4 upload verification failed.
"""
import hashlib
import sys
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[2]
REPO_NAME = "agriguardian-models"
CHECKPOINTS = [
    "vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth",
    "vision/v2_1/D/convnext_tiny/best.pth",
    "vision/v4/agriguardian_v4.pth",
]
README = """---
license: other
tags: [agriculture, plant-disease, image-classification, bioclip]
---
# AgriGuardian model checkpoints

Checkpoints served by the AgriGuardian app (Team KSHETRIX). Loaded by `backend/app/services/storage.py`
with a pinned SHA-256; see `models/vision/*/evaluation.json` in the app repository for test results.

- `models/vision/v4/agriguardian_v4.pth` — BioCLIP ViT-B/16 multi-head (health + 34 conditions live; crop head not released)
- `models/vision/v2/health_gate/...` — EfficientNet-B0 health gate (fallback)
- `models/vision/v2_1/D/convnext_tiny/best.pth` — ConvNeXt-Tiny condition classifier (fallback)

AI observations only, not a diagnosis. Treatments must be confirmed by a qualified agronomist.
"""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    api = HfApi()
    try:
        user = api.whoami()["name"]
    except Exception:
        print("Not signed in to Hugging Face. Run:  .venv\\Scripts\\hf.exe auth login")
        return 2
    repo = f"{user}/{REPO_NAME}"
    files = {rel: ROOT / "models" / Path(rel) for rel in CHECKPOINTS}
    missing = [rel for rel, path in files.items() if not path.is_file()]
    if missing:
        print("Missing checkpoint(s): " + ", ".join(missing))
        return 3
    api.create_repo(repo, repo_type="model", private=False, exist_ok=True)
    api.upload_file(path_or_fileobj=README.encode("utf-8"), path_in_repo="README.md", repo_id=repo,
                    repo_type="model", commit_message="Model card")
    remote = {f.rfilename: getattr(getattr(f, "lfs", None), "sha256", None)
              for f in api.model_info(repo, files_metadata=True).siblings}
    for rel, path in files.items():
        local_hash = sha256(path)
        name = f"models/{rel}"
        if remote.get(name) == local_hash:
            print(f"  up to date  {name}")
            continue
        print(f"  uploading   {name} ({path.stat().st_size // (1 << 20)} MB) ...")
        api.upload_file(path_or_fileobj=str(path), path_in_repo=name, repo_id=repo, repo_type="model",
                        commit_message=f"Upload {name}")
    remote = {f.rfilename: getattr(getattr(f, "lfs", None), "sha256", None)
              for f in api.model_info(repo, files_metadata=True).siblings}
    bad = [rel for rel, path in files.items() if remote.get(f"models/{rel}") != sha256(path)]
    if bad:
        print("Verification failed for: " + ", ".join(bad))
        return 4
    print(f"OK: https://huggingface.co/{repo}")
    print(f"HF_REPO={repo}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
