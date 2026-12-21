# AgriGuardian on a Hugging Face Space (Docker SDK, free CPU hardware).
# The app code comes from the public GitHub repository at a pinned commit; the three AI checkpoints come from
# the public Hugging Face model repo and are baked into the image (printed with their SHA-256 in the build log).
# Secrets are NOT in this file: add DATABASE_URL (and optionally SUPABASE_SECRET_KEY) under the Space's
# Settings -> Variables and secrets.
FROM python:3.13-slim

ARG AGRIGUARDIAN_COMMIT=main
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HOME=/tmp \
    AGRIGUARDIAN_RUNTIME=space AGRIGUARDIAN_MODEL_SOURCE=local \
    SUPABASE_URL=https://jztjggxiiieydslvxckt.supabase.co \
    SUPABASE_ANON_KEY=sb_publishable_gzU1m9nOoGdkKsPFsZAspw_Rc-Vq0i1 \
    SUPABASE_STORAGE_BUCKET=agriguardian-uploads \
    AGRIGUARDIAN_UPLOAD_DIR=/tmp/agriguardian/uploads/analyses \
    AGRIGUARDIAN_DRONE_UPLOAD_DIR=/tmp/agriguardian/uploads/drone \
    AGRIGUARDIAN_SOIL_UPLOAD_DIR=/tmp/agriguardian/uploads/soil \
    AGRIGUARDIAN_MODEL_CACHE_DIR=/tmp/agriguardian/models

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN git init -q . && git remote add origin https://github.com/Krutharth08/AgriGuardian.git \
    && git fetch -q --depth 1 origin "${AGRIGUARDIAN_COMMIT}" && git checkout -q FETCH_HEAD && rm -rf .git

RUN pip install torch==2.14.1 torchvision==0.29.1 --index-url https://download.pytorch.org/whl/cpu \
    && pip install -r requirements.txt huggingface_hub

RUN python - <<'PY'
import hashlib, shutil
from pathlib import Path
from huggingface_hub import hf_hub_download
for name in ("models/vision/v4/agriguardian_v4.pth",
             "models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth",
             "models/vision/v2_1/D/convnext_tiny/best.pth"):
    cached = hf_hub_download("krutharth/agriguardian-models", name, repo_type="model")
    target = Path("/app") / name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(cached, target)
    print("model", name, hashlib.sha256(target.read_bytes()).hexdigest())
shutil.rmtree("/tmp/.cache", ignore_errors=True)
PY

RUN mkdir -p /tmp/agriguardian && chmod -R a+rwX /tmp/agriguardian /app
EXPOSE 7860
CMD ["sh", "deploy/hf_space/start.sh"]
