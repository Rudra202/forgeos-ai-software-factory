from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"]
    api_version: str
    control_version: str
    database: Literal["ok", "unavailable", "not_configured"]
