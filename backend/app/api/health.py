from fastapi import APIRouter
from pydantic import BaseModel

from backend.app.config.settings import settings


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str


class ReadinessResponse(BaseModel):
    status: str
    service: str
    version: str
    environment: str
    llm_provider: str
    database_configured: bool
    supabase_auth_configured: bool


router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    return HealthResponse(
        status="healthy",
        service=settings.app_name,
        version=settings.app_version,
    )


@router.get("/health/ready", response_model=ReadinessResponse)
async def readiness_check() -> ReadinessResponse:
    return ReadinessResponse(
        status="ready",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        llm_provider=settings.llm_provider,
        database_configured=bool(settings.database_url),
        supabase_auth_configured=bool(settings.supabase_url),
    )
