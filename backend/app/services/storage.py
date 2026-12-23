"""Upload storage: local disk (default), Vercel Blob (AGRIGUARDIAN_STORAGE=blob) or a private Supabase Storage
bucket (AGRIGUARDIAN_STORAGE=supabase; same behaviour as Blob, see SupabaseStorage below).

The API and the job runners keep working with local paths, so every existing path-traversal check
(`path.resolve().relative_to(<upload root>)`) and size limit stays where it is. With Blob storage the
local file is only a per-instance cache under the configured upload directories (on Vercel: /tmp):

- persist(path) copies a file that was just written below an upload root to a private Blob store,
  under the pathname "<root name>/<path relative to that root>" (for example "analyses/<id>.jpg").
- ensure_local(path) downloads that Blob object back to the same local path when this instance does
  not have it (another instance handled the upload, or the instance was recycled).
- discard(path) removes both copies.

Blob objects are private and never exposed by URL; files are only read by the API and job runners,
exactly as with local disk. Paths outside the upload roots are refused (ValueError).
"""
from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import time
from pathlib import Path

logger = logging.getLogger("agriguardian.storage")
ROOT = Path(__file__).resolve().parents[3]
LOCAL = "local"
BLOB = "blob"
SUPABASE = "supabase"
HF = "hf"


def mode() -> str:
    """LOCAL, or BLOB for any remote object store (Vercel Blob or Supabase Storage): the local file is then
    only a per-instance cache. remote_backend() says which store."""
    value = os.getenv("AGRIGUARDIAN_STORAGE", LOCAL).strip().lower()
    return BLOB if value in (BLOB, SUPABASE) else LOCAL


def remote_backend() -> str:
    return SUPABASE if os.getenv("AGRIGUARDIAN_STORAGE", "").strip().lower() == SUPABASE else BLOB


def _root_from_env(variable: str, default: str) -> Path:
    path = Path(os.getenv(variable) or default)
    return path if path.is_absolute() else ROOT / path


def upload_roots() -> dict[str, Path]:
    """Blob prefix -> local upload directory. Same environment variables and defaults as the API routes."""
    return {
        "analyses": _root_from_env("AGRIGUARDIAN_UPLOAD_DIR", str(ROOT / "uploads/analyses")),
        "drone": _root_from_env("AGRIGUARDIAN_DRONE_UPLOAD_DIR", "uploads/drone"),
        "soil": _root_from_env("AGRIGUARDIAN_SOIL_UPLOAD_DIR", str(ROOT / "uploads/soil")),
    }


def blob_key(path: Path) -> str:
    """Blob pathname for a file below an upload root; ValueError for anything else."""
    resolved = Path(path).resolve()
    for prefix, root in upload_roots().items():
        try:
            relative = resolved.relative_to(root.resolve())
        except ValueError:
            continue
        if not relative.parts or any(part in ("", ".", "..") for part in relative.parts):
            break
        return f"{prefix}/{relative.as_posix()}"
    raise ValueError("Path is outside the upload directories")


class SupabaseStorage:
    """Private Supabase Storage bucket with the same three calls the code uses from vercel.blob.sync.

    Server-side only: the secret key (SUPABASE_SECRET_KEY, or a legacy service_role key) never reaches the
    browser, objects are never exposed by URL, and object names come from blob_key() (no traversal)."""

    def __init__(self):
        url = (os.getenv("SUPABASE_URL") or "").rstrip("/")
        key = os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY") or ""
        if not url.startswith("https://") or not key:
            raise RuntimeError("Supabase Storage needs SUPABASE_URL and SUPABASE_SECRET_KEY")
        self.bucket = os.getenv("SUPABASE_STORAGE_BUCKET", "agriguardian-uploads")
        self.base = f"{url}/storage/v1/object/{self.bucket}"
        self.headers = {"apikey": key}
        if key.count(".") == 2:  # legacy JWT keys also go in Authorization; new sb_secret_ keys must not
            self.headers["Authorization"] = f"Bearer {key}"

    def _url(self, pathname: str) -> str:
        from urllib.parse import quote

        return f"{self.base}/{quote(pathname, safe='/')}"

    def put_blob(self, pathname, body, *, access="private", content_type=None, allow_overwrite=True,
                 add_random_suffix=False):
        import httpx

        headers = {**self.headers, "Content-Type": content_type or "application/octet-stream",
                   "x-upsert": "true" if allow_overwrite else "false"}
        response = httpx.post(self._url(pathname), content=body, headers=headers, timeout=60)
        response.raise_for_status()

    def stream_blob(self, pathname, *, access="private"):
        import contextlib

        import httpx

        @contextlib.contextmanager
        def opened():
            with httpx.stream("GET", self._url(pathname), headers=self.headers, timeout=60) as response:
                response.raise_for_status()
                yield response.iter_bytes(1 << 16)

        return opened()

    def delete_blob(self, pathname):
        import httpx

        response = httpx.delete(self._url(pathname), headers=self.headers, timeout=30)
        if response.status_code not in (200, 204, 404):
            response.raise_for_status()


def _blob():
    if remote_backend() == SUPABASE:
        return SupabaseStorage()
    from vercel.blob import sync as blob  # imported lazily: only needed when AGRIGUARDIAN_STORAGE=blob

    return blob


def persist(path: Path, content_type: str | None = None) -> None:
    """Copy a freshly written upload to Blob storage. No-op for local storage."""
    if mode() != BLOB:
        return
    key = blob_key(path)
    data = Path(path).read_bytes()
    _blob().put_blob(key, data, access="private", content_type=content_type, allow_overwrite=True,
                     add_random_suffix=False)
    prune_local_cache(keep=Path(path))


def local_cache_budget_bytes() -> int:
    """Upper bound for local copies of Blob-backed uploads on one instance (Vercel /tmp is small and shared
    with the model cache). AGRIGUARDIAN_LOCAL_CACHE_MB, default 150 MB."""
    try:
        megabytes = float(os.getenv("AGRIGUARDIAN_LOCAL_CACHE_MB", "150"))
    except ValueError:
        megabytes = 150.0
    return max(0, int(megabytes * 1024 * 1024))


LOCAL_CACHE_MIN_AGE_S = 600  # never evict a file younger than this: a job may still be reading it


def prune_local_cache(keep: Path | None = None, now: float | None = None) -> int:
    """Blob mode only (security review D-09): delete the oldest local upload copies once the upload roots hold
    more than the budget. The Blob object stays, and ensure_local() downloads it again when needed, so this
    only bounds /tmp. Files younger than LOCAL_CACHE_MIN_AGE_S and `keep` are never removed. Returns the number
    of files removed."""
    if mode() != BLOB:
        return 0
    budget = local_cache_budget_bytes()
    now = time.time() if now is None else now
    keep_resolved = Path(keep).resolve() if keep is not None else None
    files = []
    for root in upload_roots().values():
        if not root.is_dir():
            continue
        for candidate in root.rglob("*"):
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                stat = candidate.stat()
            except OSError:
                continue
            files.append((stat.st_mtime, stat.st_size, candidate))
    total = sum(size for _, size, _ in files)
    removed = 0
    for mtime, size, candidate in sorted(files, key=lambda item: item[0]):
        if total <= budget:
            break
        if now - mtime < LOCAL_CACHE_MIN_AGE_S or (keep_resolved is not None and candidate.resolve() == keep_resolved):
            continue
        try:
            candidate.unlink()
        except OSError:
            continue
        total -= size
        removed += 1
    return removed


def ensure_local(path: Path) -> Path:
    """Return the local path, downloading the Blob copy first when this instance does not have it."""
    path = Path(path)
    if path.is_file() or mode() != BLOB:
        return path
    key = blob_key(path)
    blob = _blob()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Download next to the target and rename, so a half-written file is never visible.
    handle = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".download-", delete=False)
    try:
        with handle, blob.stream_blob(key, access="private") as download:
            for chunk in download:
                handle.write(chunk)
        os.replace(handle.name, path)
    except Exception:
        Path(handle.name).unlink(missing_ok=True)
        raise
    return path


def discard(path: Path) -> None:
    """Delete an upload that was rejected after it was stored (best effort for the Blob copy)."""
    path = Path(path)
    path.unlink(missing_ok=True)
    if mode() != BLOB:
        return
    try:
        _blob().delete_blob(blob_key(path))
    except Exception:  # noqa: BLE001 - an orphaned private object is harmless; the record was never saved
        logger.warning("Could not delete the Blob copy of a discarded upload")


# --------------------------------------------------------------------------- model checkpoints
def model_source() -> str:
    """Where inference checkpoints come from: the deployment bundle/disk (default), private Vercel Blob,
    or a Hugging Face Hub repository (AGRIGUARDIAN_MODEL_SOURCE=hf)."""
    value = os.getenv("AGRIGUARDIAN_MODEL_SOURCE", LOCAL).strip().lower()
    return value if value in (BLOB, HF) else LOCAL


def hf_model_url(relative: str) -> str:
    """Download URL of models/<relative> in the Hugging Face repo AGRIGUARDIAN_HF_MODEL_REPO."""
    repo = os.getenv("AGRIGUARDIAN_HF_MODEL_REPO", "").strip().strip("/")
    if not repo or repo.count("/") != 1:
        raise ValueError("Set AGRIGUARDIAN_HF_MODEL_REPO to <owner>/<repo> to load models from Hugging Face")
    kind = os.getenv("AGRIGUARDIAN_HF_MODEL_REPO_TYPE", "model").strip().lower()
    prefix = "datasets/" if kind == "dataset" else ""
    revision = os.getenv("AGRIGUARDIAN_HF_MODEL_REVISION", "main").strip() or "main"
    return f"https://huggingface.co/{prefix}{repo}/resolve/{revision}/models/{relative}"


def _stream_hf(relative: str):
    """Yield the bytes of models/<relative> from Hugging Face. HF_TOKEN (read-only) is sent when set."""
    import httpx

    headers = {}
    token = os.getenv("HF_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.stream("GET", hf_model_url(relative), headers=headers, follow_redirects=True,
                      timeout=httpx.Timeout(60.0, connect=10.0)) as response:
        response.raise_for_status()
        yield from response.iter_bytes(1 << 20)


# SHA-256 of the released checkpoints, keyed by their path below models/ (security review D-08). A checkpoint
# downloaded from Blob must match before it is loaded, so a replaced Blob object (leaked read-write token) cannot
# swap the model. Extra or replacement pins: AGRIGUARDIAN_MODEL_SHA256="<path below models/>=<hex>,...".
MODEL_SHA256 = {
    "vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth":
        "1cd0c3d0ee4a6c328072830728a0be5bd7064e18747cfd23d712bf4bf1b358e4",
    "vision/v2_1/D/convnext_tiny/best.pth":
        "cd96cd6c877b3e2fa9c3690bc77dc436c927167a32e8f9821ad99f69ca582299",
}


def model_sha256_pins() -> dict[str, str]:
    pins = dict(MODEL_SHA256)
    for item in os.getenv("AGRIGUARDIAN_MODEL_SHA256", "").split(","):
        name, _, digest = item.strip().partition("=")
        if name and len(digest.strip()) == 64:
            pins[name.strip().strip("/")] = digest.strip().lower()
    return pins


class ModelIntegrityError(ValueError):
    """A downloaded checkpoint does not match its pinned SHA-256."""


def model_cache_dir() -> Path:
    return Path(os.getenv("AGRIGUARDIAN_MODEL_CACHE_DIR") or Path(tempfile.gettempdir()) / "agriguardian-models")


def ensure_model_file(path: Path) -> Path:
    """Checkpoint path to load. With AGRIGUARDIAN_MODEL_SOURCE=blob a checkpoint below the repository's
    models/ folder that is not on disk is downloaded once per instance from the private Blob object
    "models/<path below models/>" into the model cache directory."""
    path = Path(path)
    source = model_source()
    if path.is_file() or source == LOCAL:
        return path
    try:
        relative = path.resolve().relative_to((ROOT / "models").resolve())
    except ValueError:
        return path
    if not relative.parts or ".." in relative.parts:
        return path
    target = model_cache_dir() / relative
    if target.is_file():
        return target
    expected = model_sha256_pins().get(relative.as_posix())
    if expected is None:
        logger.warning("No SHA-256 pin for checkpoint models/%s; it is loaded with weights_only=True only",
                       relative.as_posix())
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=target.parent, prefix=".download-", delete=False)
    digest = hashlib.sha256()
    try:
        with handle:
            if source == HF:
                for chunk in _stream_hf(relative.as_posix()):
                    digest.update(chunk)
                    handle.write(chunk)
            else:
                with _blob().stream_blob(f"models/{relative.as_posix()}", access="private") as download:
                    for chunk in download:
                        digest.update(chunk)
                        handle.write(chunk)
        if expected is not None and digest.hexdigest() != expected:
            raise ModelIntegrityError(f"Checkpoint models/{relative.as_posix()} does not match its pinned SHA-256")
        os.replace(handle.name, target)
    except Exception:
        Path(handle.name).unlink(missing_ok=True)
        raise
    return target
