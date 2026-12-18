from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.core.config import Settings, get_settings
from app.schemas.health import HealthResponse, ReadinessResponse
from app.services.readiness import check_readiness

router = APIRouter()


@router.get("", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", service="MeetingMind API")


@router.get("/ready", response_model=ReadinessResponse, responses={503: {"model": ReadinessResponse}})
async def ready(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> ReadinessResponse:
    """Readiness: database, Redis and object storage must all be reachable."""
    checks = await check_readiness(settings)
    healthy = all(value == "ok" for value in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ok" if healthy else "degraded", service="MeetingMind API", checks=checks)


@router.get("/notice")
async def notice(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, str]:
    """Public: the operator's banner text (empty unless set), shown before anyone signs in."""
    return {"notice": settings.demo_notice}
