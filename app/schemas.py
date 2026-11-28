
from typing import Literal
from pydantic import BaseModel, Field


class JobCreate(BaseModel):
    idempotency_key: str = Field(min_length=1)
    team: str = Field(min_length=1)
    gpus: Literal[1, 2, 4, 8]
    estimated_minutes: int = Field(gt=0)
    priority: Literal["low", "normal", "high"] = "normal"


class JobResponse(BaseModel):
    id: str
    idempotency_key: str
    team: str
    gpus: int
    estimated_minutes: int
    priority: str
    status: str

    model_config = {"from_attributes": True}
