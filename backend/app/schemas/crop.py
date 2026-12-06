from pydantic import BaseModel, ConfigDict


class CropResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    name: str
    aliases: list[str]
    growth_stages: list[str]
    active: bool
