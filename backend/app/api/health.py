from fastapi import APIRouter
from fastapi.responses import JSONResponse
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
    database_connected: bool | None = None
    supabase_auth_configured: bool


router = APIRouter()


def check_database_connection(database_url: str | None) -> bool | None:
    """Runs a fast PostgreSQL ping when a database URL is configured."""
    if not database_url:
        return None
    try:
        import psycopg

        with psycopg.connect(database_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1").fetchone()
        return True
    except Exception:
        return False


@router.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    return HealthResponse(
        status="healthy",
        service=settings.app_name,
        version=settings.app_version,
    )


@router.get("/health/ready", response_model=ReadinessResponse)
async def readiness_check() -> JSONResponse:
    db_configured = bool(settings.database_url)
    db_connected = check_database_connection(settings.database_url)
    is_ready = db_connected is not False

    payload = ReadinessResponse(
        status="ready" if is_ready else "degraded",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        llm_provider=settings.llm_provider,
        database_configured=db_configured,
        database_connected=db_connected,
        supabase_auth_configured=bool(settings.supabase_url),
    )
    return JSONResponse(
        status_code=200 if is_ready else 503,
        content=payload.model_dump(),
    )
