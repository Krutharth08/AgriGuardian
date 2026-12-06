from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.auth import AuthenticatedUser, get_current_user
from backend.app.database import get_db
from backend.app.schemas.job import JobResponse
from database.models import BackgroundJob


router = APIRouter(prefix="/jobs", tags=["Jobs"])


@router.get("", response_model=list[JobResponse])
def list_jobs(user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.scalars(select(BackgroundJob).where(BackgroundJob.owner_id == user.id).order_by(BackgroundJob.queued_at.desc()).limit(100)).all()


@router.get("/{job_id}", response_model=JobResponse)
def get_job(job_id: UUID, user: AuthenticatedUser = Depends(get_current_user), db: Session = Depends(get_db)):
    job = db.scalar(select(BackgroundJob).where(BackgroundJob.id == job_id, BackgroundJob.owner_id == user.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job
