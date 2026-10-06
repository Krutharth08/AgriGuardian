from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.api.v1.analysis import router as analysis_router
from backend.app.api.v1.crop_cycles import router as crop_cycles_router
from backend.app.api.v1.farms import router as farms_router
from backend.app.api.v1.fields import (
    farms_router as farm_fields_router,
    router as fields_router,
)
from backend.app.database import get_db


app = FastAPI(
    title="AgriGuardian API",
    description="AI-powered agricultural intelligence platform",
    version="0.1.0",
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