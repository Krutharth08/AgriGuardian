from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.api.v1.analysis import live_router, router as analysis_router
from backend.app.api.v1.crop_cycles import router as crop_cycles_router
from backend.app.api.v1.farms import router as farms_router
from backend.app.api.v1.fields import (
    farms_router as farm_fields_router,
    router as fields_router,
)
from backend.app.database import get_db
from backend.app.services.ai_inference import service as ai_inference_service


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ai_inference_service.load()
    yield


app = FastAPI(
    title="AgriGuardian API",
    description="AI-powered agricultural intelligence platform",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:4173",
        "http://localhost:4173",
        "http://127.0.0.1:5500",
        "http://localhost:5500",
    ],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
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
    readiness_data = ai_inference_service.readiness()
    try:
        db.execute(text("SELECT 1")).scalar_one()
        readiness_data["database"] = "ok"
    except Exception as exc:
        readiness_data["database"] = "unavailable"
        readiness_data["database_error"] = f"{type(exc).__name__}: {exc}"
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


# AI Analysis endpoints
app.include_router(
    analysis_router,
    prefix="/api/v1",
)
app.include_router(live_router, prefix="/api/v1")
