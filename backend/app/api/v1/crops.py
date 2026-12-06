from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.schemas.crop import CropResponse
from database.models import CropCatalog


router = APIRouter(prefix="/crops", tags=["Crops"])


@router.get("", response_model=list[CropResponse])
def get_crops(
    _user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return db.scalars(select(CropCatalog).where(CropCatalog.active.is_(True)).order_by(CropCatalog.name)).all()
