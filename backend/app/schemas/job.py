from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_type: str
    status: str
    payload: dict
    result: dict | None
    error: str | None
    attempts: int
    queued_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime
