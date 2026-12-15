from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    status: str
    service: str

    model_config = ConfigDict(extra="forbid")


class ReadinessResponse(BaseModel):
    status: str
    service: str
    checks: dict[str, str]

    model_config = ConfigDict(extra="forbid")
