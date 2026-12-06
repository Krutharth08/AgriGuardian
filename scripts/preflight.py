"""Pre-flight check before testing AgriGuardian locally. Read-only; never prints secret values.

    .\\.venv\\Scripts\\python.exe scripts\\preflight.py            # quick checks
    .\\.venv\\Scripts\\python.exe scripts\\preflight.py --models   # also load the vision models
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RESULTS: list[tuple[str, str, str]] = []
REQUIRED_ENV = ["POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "SUPABASE_URL", "SUPABASE_ANON_KEY"]


def record(status: str, check: str, detail: str = "") -> None:
    RESULTS.append((status, check, detail))
    print(f"[{status:4}] {check}{' - ' + detail if detail else ''}", flush=True)


def load_env() -> dict[str, str]:
    values = {}
    env_file = ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    values.update({key: os.environ[key] for key in REQUIRED_ENV if os.environ.get(key)})
    return values


def check_python() -> None:
    record("PASS" if sys.version_info >= (3, 12) else "WARN", "Python version", sys.version.split()[0])
    missing = [name for name in ("fastapi", "uvicorn", "sqlalchemy", "alembic", "psycopg", "pydantic_settings", "httpx", "multipart", "PIL", "torch", "torchvision")
               if importlib.util.find_spec(name) is None]
    record("FAIL" if missing else "PASS", "Python packages", f"missing: {', '.join(missing)} (pip install -r requirements.txt)" if missing else "all runtime packages installed")


def check_env(env: dict[str, str]) -> None:
    if not (ROOT / ".env").is_file():
        record("FAIL", ".env file", "missing; copy .env.example to .env and fill it in")
    missing = [key for key in REQUIRED_ENV if not env.get(key)]
    record("FAIL" if missing else "PASS", "Required settings", f"not set: {', '.join(missing)}" if missing else "all set (values not shown)")
    key = env.get("SUPABASE_ANON_KEY", "")
    if key and ("service_role" in key or key.startswith("sb_secret_")):
        record("FAIL", "Supabase key type", "SUPABASE_ANON_KEY looks like a secret/service-role key; use the public anon key")


def check_frontend(env: dict[str, str]) -> None:
    config = (ROOT / "frontend/config.js").read_text(encoding="utf-8")
    values = dict(re.findall(r"(apiBaseUrl|supabaseUrl|supabaseAnonKey)\s*:\s*['\"]([^'\"]*)['\"]", config))
    if not values.get("supabaseUrl") or not values.get("supabaseAnonKey"):
        record("FAIL", "frontend/config.js", "supabaseUrl or supabaseAnonKey is empty")
        return
    key = values["supabaseAnonKey"]
    if "service_role" in key or key.startswith("sb_secret_"):
        record("FAIL", "frontend/config.js key", "this is a secret key and must never be in the browser")
    elif env.get("SUPABASE_URL") and values["supabaseUrl"].rstrip("/") != env["SUPABASE_URL"].rstrip("/"):
        record("FAIL", "Supabase project match", "frontend/config.js and .env point at different Supabase projects")
    else:
        record("PASS", "frontend/config.js", f"API {values.get('apiBaseUrl', '?')}; public Supabase key present")


def check_supabase(env: dict[str, str]) -> None:
    url, key = env.get("SUPABASE_URL"), env.get("SUPABASE_ANON_KEY")
    if not url or not key:
        return
    request = urllib.request.Request(f"{url.rstrip('/')}/auth/v1/settings", headers={"apikey": key})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            settings = json.loads(response.read().decode("utf-8"))
        providers = [name for name, enabled in (settings.get("external") or {}).items() if enabled is True]
        record("PASS", "Supabase reachable", f"sign-in methods enabled: {', '.join(providers) or 'none'}")
        if not (settings.get("external") or {}).get("email"):
            record("WARN", "Supabase email sign-in", "email provider is off; enable it or use Google/phone")
    except urllib.error.HTTPError as exc:
        record("FAIL", "Supabase reachable", f"HTTP {exc.code}; check SUPABASE_URL and the anon key")
    except urllib.error.URLError as exc:
        reason = str(getattr(exc, "reason", exc))
        hint = ""
        if "getaddrinfo" in reason or "Name or service" in reason or "11001" in reason:
            hint = " - the project host does not resolve: check the project still exists and is not paused in the Supabase dashboard, and that you are online"
        elif "CERTIFICATE" in reason.upper():
            hint = " - TLS certificate check failed: a proxy/antivirus may be intercepting HTTPS"
        record("FAIL", "Supabase reachable", f"{reason}{hint}")
    except Exception as exc:
        record("FAIL", "Supabase reachable", f"{type(exc).__name__}: {exc}")


def check_database() -> None:
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from sqlalchemy import text
        from database.session import engine
        head = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()
        with engine.connect() as connection:
            postgis = connection.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'postgis'")).scalar()
            try:
                current = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
            except Exception:
                current = None
            admins = None
            if current:
                admins = connection.execute(text("SELECT count(*) FROM users WHERE role = 'admin'")).scalar()
        record("PASS", "PostgreSQL connection", "connected")
        record("PASS" if postgis else "WARN", "PostGIS", f"version {postgis}" if postgis else "not enabled yet (the migrations enable it)")
        if current == head:
            record("PASS", "Database migrations", f"at head {head}")
        else:
            record("FAIL", "Database migrations", f"database at {current or 'none'}, code head {head}: run python -m alembic upgrade head")
        if admins == 0:
            record("WARN", "Admin user", "none yet; after signing in once run: UPDATE users SET role='admin' WHERE email='you@example.com';")
    except Exception as exc:
        record("FAIL", "PostgreSQL connection", f"{type(exc).__name__}; check PostgreSQL is running and POSTGRES_* settings")


def check_models(load: bool) -> None:
    from backend.app.services import ai_inference
    for name, path in (("Health Gate checkpoint", ai_inference.HEALTH_CHECKPOINT), ("Condition checkpoint", ai_inference.CONDITION_CHECKPOINT)):
        record("PASS" if path.is_file() else "FAIL", name, str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path))
    crop_eval = ai_inference.CROP_VALIDATOR_CHECKPOINT.with_name("evaluation.json")
    if crop_eval.is_file():
        releasable = json.loads(crop_eval.read_text(encoding="utf-8")).get("releasable")
        record("PASS" if releasable else "WARN", "Crop Validator", "trained and enabled" if releasable else "trained but below its release bar (crop check stays off)")
    else:
        record("WARN", "Crop Validator", "not trained (optional); run scripts/v3/train_crop_validator.py")
    import torch
    record("PASS" if torch.cuda.is_available() else "WARN", "GPU", torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CUDA not available; inference will use CPU")
    if load:
        service = ai_inference.AIInferenceService()
        service.load()
        models = service.readiness()["models"]
        ok = all(value == "ready" for value in models.values())
        record("PASS" if ok else "FAIL", "Models load", ", ".join(f"{k}: {v}" for k, v in models.items()))


def check_uploads() -> None:
    from backend.app.api.v1.analysis import UPLOAD_DIR
    try:
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        probe = UPLOAD_DIR / ".preflight_write_test"
        probe.write_bytes(b"ok")
        probe.unlink()
        record("PASS", "Upload folder writable", str(UPLOAD_DIR))
    except Exception as exc:
        record("FAIL", "Upload folder writable", type(exc).__name__)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", action="store_true", help="also load both vision models (slower)")
    args = parser.parse_args()
    env = load_env()
    for key, value in env.items():
        os.environ.setdefault(key, value)
    check_python()
    check_env(env)
    check_frontend(env)
    check_supabase(env)
    if all(env.get(key) for key in ("POSTGRES_USER", "POSTGRES_PASSWORD")):
        check_database()
        check_uploads()
    check_models(args.models)
    failures = sum(status == "FAIL" for status, _, _ in RESULTS)
    warnings = sum(status == "WARN" for status, _, _ in RESULTS)
    print(f"\n{failures} failure(s), {warnings} warning(s). " + ("Ready to start: scripts\\start_local.ps1" if not failures else "Fix the failures above first."))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
