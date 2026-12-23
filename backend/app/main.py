from contextlib import asynccontextmanager
import logging
import os
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.api.v1.analysis import live_router, router as analysis_router
from backend.app.api.v1.actions import router as actions_router
from backend.app.api.v1.admin_models import router as admin_models_router
from backend.app.api.v1.auth_events import router as auth_events_router
from backend.app.api.v1.notifications import router as notifications_router
from backend.app.api.v1.jobs import router as jobs_router
from backend.app.api.v1.outcomes import router as outcomes_router
from backend.app.api.v1.crop_cycles import router as crop_cycles_router
from backend.app.api.v1.crops import router as crops_router
from backend.app.api.v1.feedback import router as feedback_router
from backend.app.api.v1.farm_memory import router as farm_memory_router
from backend.app.api.v1.admin_reviews import router as admin_reviews_router
from backend.app.api.v1.farms import router as farms_router
from backend.app.api.v1.fields import (
    farms_router as farm_fields_router,
    router as fields_router,
)
from backend.app.api.v1.field_services import (
    recommendation_router,
    risk_router,
    satellite_router,
)
from backend.app.api.v1.users import router as users_router
from backend.app.api.v1.video_analyses import router as video_analyses_router
from backend.app.api.v1.treatments import router as treatments_router
from backend.app.api.v1.orders import router as orders_router
from backend.app.api.v1.stores import router as stores_router
from backend.app.api.v1.operators import router as operators_router
from backend.app.api.v1.admin_drone import router as admin_drone_router
from backend.app.api.v1.missions import router as missions_router
from backend.app.api.v1.push import router as push_router
from backend.app.api.v1.weather_alerts import router as weather_router
from backend.app.api.v1.estimates import router as estimates_router
from backend.app.api.v1.internal import router as internal_router
from backend.app.api.v1.workflows import router as workflows_router
from backend.app.api.v1.treatment_reviews import router as treatment_reviews_router
from backend.app.api.v1.soil import router as soil_router
from backend.app.api.v1.agronomists import router as agronomists_router, admin_router as admin_agronomists_router
from backend.app.core.body_limit import BodySizeLimitMiddleware
from backend.app.database import get_db
from backend.app.services import runtime
from backend.app.services.ai_service import service as ai_inference_service

logger = logging.getLogger("agriguardian.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Local: load both models once at startup (unchanged). Vercel: load lazily on the first analysis or
    # readiness check, so cold starts of unrelated requests do not pay for it.
    if not runtime.is_vercel():
        ai_inference_service.load()
    yield


def api_docs_enabled() -> bool:
    """Swagger UI and the OpenAPI document. On by default locally; off on Vercel (security review D-06: the
    public deployment does not need to publish its route map) unless AGRIGUARDIAN_EXPOSE_API_DOCS=1."""
    flag = os.getenv("AGRIGUARDIAN_EXPOSE_API_DOCS", "").strip().lower()
    if flag in ("1", "true", "yes"):
        return True
    if flag in ("0", "false", "no"):
        return False
    return not runtime.is_vercel()


_DOCS = api_docs_enabled()
app = FastAPI(
    title="AgriGuardian API",
    description="AI-powered agricultural intelligence platform",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if _DOCS else None,
    redoc_url="/redoc" if _DOCS else None,
    openapi_url="/openapi.json" if _DOCS else None,
)

# Security review D-05: headers for every API response. The API only returns JSON and file downloads, so it
# needs no content sources at all; Swagger UI (local only by default) keeps FastAPI's own page.
API_SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),  # S-12: downloads (.plan JSON, CSV) are never content-sniffed
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
    ("Cross-Origin-Resource-Policy", "same-site"),
)
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


def apply_security_headers(path: str, headers) -> None:
    for name, value in API_SECURITY_HEADERS:
        if name == "Content-Security-Policy" and path.startswith(DOCS_PATHS):
            continue
        headers.setdefault(name, value)
    if path.startswith("/api/"):
        # Per-user data must not stay in shared browser or proxy caches.
        headers.setdefault("Cache-Control", "no-store")


@app.middleware("http")
async def request_context(request: Request, call_next):
    request.state.request_id = str(uuid4())
    if runtime.is_vercel():
        # Vercel Blob credentials come from the per-request OIDC header; the SDK reads them from this context
        # (and caches the token for background work that runs after the response).
        from vercel.headers import set_headers

        set_headers({key: value for key, value in request.headers.items()})
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    apply_security_headers(request.url.path, response.headers)
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error_response(request: Request, exc: StarletteHTTPException):
    return JSONResponse(status_code=exc.status_code, headers=exc.headers, content={"detail": exc.detail, "request_id": getattr(request.state, "request_id", None)})


@app.exception_handler(RequestValidationError)
async def validation_error_response(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(exc.errors()), "request_id": getattr(request.state, "request_id", None)})


@app.exception_handler(Exception)
async def unhandled_error_response(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", "unknown")
    logger.exception("Unhandled API error request_id=%s", request_id)
    return JSONResponse(status_code=500, content={"detail": "An internal error occurred.", "request_id": request_id})
DEFAULT_CORS_ORIGINS = (
    "http://127.0.0.1:4173",
    "http://localhost:4173",
    "http://127.0.0.1:5500",
    "http://localhost:5500",
)
# Comma-separated list, e.g. AGRIGUARDIAN_CORS_ORIGINS=https://app.example.org
CORS_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv("AGRIGUARDIAN_CORS_ORIGINS", ",".join(DEFAULT_CORS_ORIGINS)).split(",")
    if origin.strip()
]
# Security S-04: whole-body size caps for the drone upload routes. Added before CORS so that
# CORSMiddleware wraps it and 413 answers still carry CORS headers.
app.add_middleware(BodySizeLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    # Drone feature: the frontend reads the plan hash and download file name.
    expose_headers=["X-Plan-SHA256", "Content-Disposition", "X-Request-ID"],
)


@app.get("/")
def root():
    return {
        "name": "AgriGuardian",
        "status": "online",
        "version": "0.1.0",
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": "AgriGuardian API",
    }


@app.get("/health/db")
def database_health(
    db: Session = Depends(get_db),
):
    """Check whether the API can communicate with PostgreSQL."""
    result = db.execute(text("SELECT 1"))
    result.scalar_one()

    return {
        "status": "healthy",
        "database": "connected",
        "service": "AgriGuardian API",
    }


@app.get("/api/v1/health/ready")
def readiness(db: Session = Depends(get_db)):
    if runtime.is_vercel():
        ai_inference_service.load()  # lazy, once per instance; returns at once when both models are ready
    readiness_data = ai_inference_service.readiness()
    try:
        db.execute(text("SELECT 1")).scalar_one()
        readiness_data["database"] = "ok"
    except Exception:
        # The exception text can contain host names or credentials; keep it in
        # server logs and give clients a stable, non-sensitive message.
        logger.exception("Readiness database check failed")
        readiness_data["database"] = "unavailable"
        readiness_data["database_error"] = "Database connection failed. Check PostgreSQL and the POSTGRES_* settings (or DATABASE_URL)."
    model_ready = all(value == "ready" for value in readiness_data["models"].values())
    is_ready = readiness_data["database"] == "ok" and model_ready
    readiness_data["status"] = "ready" if is_ready else "not_ready"
    if not is_ready:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=readiness_data)
    return readiness_data


# Farm endpoints
app.include_router(
    farms_router,
    prefix="/api/v1",
)


# Field endpoints
app.include_router(
    fields_router,
    prefix="/api/v1",
)


# Farm → Fields endpoints
app.include_router(
    farm_fields_router,
    prefix="/api/v1",
)


# Crop Cycle endpoints
app.include_router(
    crop_cycles_router,
    prefix="/api/v1",
)
app.include_router(crops_router, prefix="/api/v1")
app.include_router(feedback_router, prefix="/api/v1")
app.include_router(farm_memory_router, prefix="/api/v1")
app.include_router(actions_router, prefix="/api/v1")
app.include_router(weather_router, prefix="/api/v1")
app.include_router(satellite_router, prefix="/api/v1")
app.include_router(risk_router, prefix="/api/v1")
app.include_router(recommendation_router, prefix="/api/v1")
app.include_router(admin_models_router, prefix="/api/v1")
app.include_router(auth_events_router, prefix="/api/v1")
app.include_router(notifications_router, prefix="/api/v1")
app.include_router(jobs_router, prefix="/api/v1")
app.include_router(outcomes_router, prefix="/api/v1")
app.include_router(admin_reviews_router, prefix="/api/v1")


# AI Analysis endpoints
app.include_router(
    analysis_router,
    prefix="/api/v1",
)
app.include_router(live_router, prefix="/api/v1")
app.include_router(users_router, prefix="/api/v1")


# Drone spraying feature (docs/drone/PRODUCT_SPEC.md)
app.include_router(video_analyses_router, prefix="/api/v1")
app.include_router(treatments_router, prefix="/api/v1")
app.include_router(orders_router, prefix="/api/v1")
app.include_router(stores_router, prefix="/api/v1")
app.include_router(operators_router, prefix="/api/v1")
app.include_router(admin_drone_router, prefix="/api/v1")
app.include_router(missions_router, prefix="/api/v1")
app.include_router(push_router, prefix="/api/v1")


# Farm planning: weather alerts, crop records, yield and income estimates (docs/farm_planning/SPEC.md)
app.include_router(estimates_router, prefix="/api/v1")


# Scheduled background work for serverless hosting; 404 unless CRON_SECRET is set (docs/deploy/VERCEL.md)
app.include_router(workflows_router, prefix="/api/v1")
app.include_router(treatment_reviews_router, prefix="/api/v1")
app.include_router(internal_router, prefix="/api/v1")
app.include_router(soil_router, prefix="/api/v1")
app.include_router(agronomists_router, prefix="/api/v1")
app.include_router(admin_agronomists_router, prefix="/api/v1")
