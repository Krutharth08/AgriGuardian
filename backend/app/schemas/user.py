from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    language: str | None = Field(default=None, min_length=2, max_length=16)
    location: str | None = Field(default=None, max_length=255)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str | None
    phone: str | None
    name: str | None
    profile_photo_url: str | None
    language: str
    role: str
    location: str | None
    created_at: datetime
    updated_at: datetime


class PreferencesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weather_alerts_enabled: bool | None = None


class PreferencesResponse(BaseModel):
    weather_alerts_enabled: bool
