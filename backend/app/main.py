import logging
import shutil

from fastapi import FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.core.config import settings
from app.core.database import async_session_factory, engine
from app.core.exception_handlers import register_exception_handlers
from app.core.lifespan import lifespan
from app.middleware.audit import AuditMiddleware
from app.middleware.csrf import CSRFMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.request_id import RequestIdMiddleware

logger = logging.getLogger(__name__)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers to all responses."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        # Standard security headers
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"

        # Content Security Policy (CSP)
        # Restrictive CSP for production - adjust based on your needs
        csp_directives = {
            "default-src": ["'self'"],
            "script-src": ["'self'", "'unsafe-inline'"],  # Adjust for your frontend
            "style-src": ["'self'", "'unsafe-inline'"],
            "img-src": ["'self'", "data:", "blob:", "*"],  # Allow images from storage
            "font-src": ["'self'", "data:"],
            "connect-src": ["'self'", settings.MINIO_ENDPOINT.split(":")[0] if ":" in settings.MINIO_ENDPOINT else settings.MINIO_ENDPOINT],
            "media-src": ["'self'", "blob:", "data:", "*"],  # Allow media from storage
            "object-src": ["'none'"],
            "base-uri": ["'self'"],
            "form-action": ["'self'"],
            "frame-ancestors": ["'none'"],
        }

        csp_string = "; ".join(
            f"{directive} {' '.join(values)}"
            for directive, values in csp_directives.items()
        )
        response.headers["Content-Security-Policy"] = csp_string

        # Permissions Policy (formerly Feature Policy)
        permissions_policy = [
            "accelerometer=()",
            "camera=()",
            "geolocation=()",
            "gyroscope=()",
            "magnetometer=()",
            "microphone=()",
            "payment=(self)",
            "usb=()",
            "fullscreen=(self)",
        ]
        response.headers["Permissions-Policy"] = ", ".join(permissions_policy)

        # Cache control for API responses
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"

        return response


if settings.APP_ENV == "production":
    if not settings.YOOKASSA_SHOP_ID or not settings.YOOKASSA_SECRET_KEY:
        raise RuntimeError(
            "Production mode requires YOOKASSA_SHOP_ID and YOOKASSA_SECRET_KEY. "
            "Mock payment mode is disabled in production."
        )

app = FastAPI(
    title="DarAgent API",
    version="0.1.0",
    description="AI-сервис персональных видеопоздравлений",
    lifespan=lifespan,
)

# Register global exception handlers
register_exception_handlers(app)

app.add_middleware(RequestIdMiddleware)
app.add_middleware(CSRFMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(AuditMiddleware)

# Configure CORS with stricter settings for production
if settings.APP_ENV == "production":
    # In production, only allow explicitly configured origins
    cors_origins = settings.CORS_ORIGINS
    # Filter out localhost origins in production
    cors_origins = [origin for origin in cors_origins if "localhost" not in origin]
else:
    cors_origins = settings.CORS_ORIGINS

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-CSRF-Token"],
    expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset"],
    max_age=600,  # Cache preflight requests for 10 minutes
)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/health/detailed")
async def health_detailed():
    db_ok = False
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    disk = shutil.disk_usage("/")
    disk_used_percent = (disk.used / disk.total) * 100 if disk.total > 0 else 0

    monitoring_ok = True
    metrics = {}
    try:
        async with async_session_factory() as session:
            from app.services.monitoring.service import MonitoringService
            monitor = MonitoringService(session)
            metrics = await monitor.collect_system_metrics()
    except Exception:
        monitoring_ok = False

    from app.integrations.ai.registry import create_provider_registry

    registry = create_provider_registry()
    ai_providers_status = {}
    ai_ok = True
    provider_attrs = (
        "text_providers",
        "image_providers",
        "video_providers",
        "voice_providers",
        "music_providers",
    )
    for attr in provider_attrs:
        providers = getattr(registry, attr, [])
        for p in providers:
            try:
                healthy = await p.healthcheck()
                ai_providers_status[f"{p.name}"] = healthy
                if not healthy:
                    ai_ok = False
            except Exception:
                ai_providers_status[f"{p.name}"] = False
                ai_ok = False

    storage_ok = True
    try:
        from app.integrations.storage.factory import get_storage_provider
        storage = get_storage_provider()
        storage_ok = await storage.healthcheck()
    except Exception:
        storage_ok = False

    redis_ok = metrics.get("components", {}).get("redis", False)
    ready = db_ok and monitoring_ok and ai_ok and storage_ok and bool(redis_ok)

    payload = {
        "status": "ok" if ready else "degraded",
        "database": db_ok,
        "redis": redis_ok,
        "ai_providers": ai_providers_status,
        "storage": storage_ok,
        "disk": {
            "total": disk.total,
            "used": disk.used,
            "free": disk.free,
            "used_percent": disk_used_percent,
        },
        "disk_alert": disk_used_percent > 90,
        "queue_depth": metrics.get("queue_depth", {}),
        "user_count": metrics.get("user_count", 0),
        "components": {
            "database": int(db_ok),
            "redis": int(redis_ok),
            "ai": int(ai_ok),
            "storage": int(storage_ok),
            "disk": int(disk_used_percent < 90),
        },
    }
    # Readiness must fail when a required dependency is unavailable, otherwise
    # Compose keeps sending traffic to a degraded API.
    return JSONResponse(
        content=payload,
        status_code=status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE,
    )


@app.get("/metrics")
async def metrics():
    from app.services.monitoring.service import MonitoringService

    async with async_session_factory() as session:
        monitor = MonitoringService(session)
        await monitor.collect_system_metrics()
        return Response(content=monitor.get_metrics(), media_type=MonitoringService.CONTENT_TYPE)


from app.api.v1.router import v1_router  # noqa: E402

app.include_router(v1_router)
