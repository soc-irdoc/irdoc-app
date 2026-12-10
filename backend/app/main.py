"""
IRDoc FastAPI application entry point.
"""
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.core.config import settings
from app.core.limiter import limiter


def _configure_app_logging() -> None:
    """Send the app's own INFO logs to stderr. uvicorn configures only its own
    loggers, so without this `app.*` and `irp` messages below WARNING were lost
    (e.g. which SSO role mapping a sign-in matched, #172)."""
    import logging

    for name in ("app", "irp"):
        log = logging.getLogger(name)
        if log.handlers:
            continue
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s - %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        # Keep propagating: nothing sits on the root logger under uvicorn, and
        # pytest's caplog listens there.
        log.propagate = True


_configure_app_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: verify DB connectivity
    from app.core.database import engine
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: None)  # ping

    # Start Redis → Socket.io bridge
    from app.sio import start_redis_subscriber, watch_connections
    _ws_tasks = [asyncio.create_task(start_redis_subscriber()), asyncio.create_task(watch_connections())]

    # The MCP server for AI assistants (#209)
    from app.mcp_server.app import running
    async with running(app):
        yield

    # Shutdown
    for task in _ws_tasks:
        task.cancel()
    await asyncio.gather(*_ws_tasks, return_exceptions=True)
    await engine.dispose()


application = FastAPI(
    title="IRDoc API",
    description="Incident Response Documentation Platform",
    version=settings.VERSION,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

# Rate limiting
application.state.limiter = limiter
application.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS
application.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Webhook Payload Size Middleware ────────────────────────────────────────────
@application.middleware("http")
async def limit_webhook_body_size(request: Request, call_next):
    if request.url.path.startswith("/api/v1/external/"):
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                cl_int = int(content_length)
            except ValueError:
                return JSONResponse(status_code=400, content={"error": "Invalid Content-Length header"})
            if cl_int > settings.WEBHOOK_MAX_PAYLOAD_BYTES:
                return JSONResponse(status_code=413, content={"error": "Payload too large"})
    return await call_next(request)


# ─── Security Headers Middleware ────────────────────────────────────────────────
_APP_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "connect-src 'self' ws: wss:; "
    "frame-ancestors 'none';"
)
# Stored attachments under /api/v1/files/ may be framed by the app itself - the
# PDF preview is an <iframe> (#137). Nothing else may frame them, and they get
# no scripts at all. object-src 'self' lets the browser's PDF viewer load.
# Must match the /api/v1/files/ values in frontend/nginx/irdoc-security-headers.conf:
# the browser enforces both copies.
_FILES_CSP = (
    "default-src 'none'; "
    "style-src 'unsafe-inline'; "
    "img-src 'self' data:; "
    "object-src 'self'; "
    "frame-ancestors 'self';"
)


@application.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    is_file = request.url.path.startswith("/api/v1/files/")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if is_file else "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = _FILES_CSP if is_file else _APP_CSP
    if settings.COOKIE_SECURE:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


# ─── Global exception handler (never leak internals) ───────────────────────────
@application.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import logging
    logging.getLogger("irp").exception("Unhandled error: %s", exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"data": None, "error": "Internal server error"},
    )


# ─── Health ─────────────────────────────────────────────────────────────────────
@application.get("/api/health", tags=["health"])
async def health():
    from app.core.database import engine
    from app.core.debounce import get_redis
    from app.services.storage.resolver import get_storage_backend

    db_ok = False
    redis_ok = False
    storage_ok = False

    try:
        async with engine.begin() as conn:
            await conn.execute(__import__("sqlalchemy").text("SELECT 1"))
        db_ok = True
    except Exception:
        pass

    try:
        redis = get_redis()
        await redis.ping()
        redis_ok = True
    except Exception:
        pass

    try:
        backend = get_storage_backend()
        storage_ok = await backend.test_connection()
    except Exception:
        pass

    all_ok = db_ok and redis_ok and storage_ok
    return JSONResponse(
        status_code=status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        content={
            "status": "ok" if all_ok else "degraded",
            "db": db_ok,
            "redis": redis_ok,
            "storage": storage_ok,
        },
    )


# ─── Routers ────────────────────────────────────────────────────────────────────
# Load all integration plugins on startup
import app.plugins  # noqa: F401, E402
from app.api.v1 import (  # noqa: E402
    admin,
    ai,
    ai_config,
    api_keys,
    assets,
    assistants,
    attachments,
    audit,
    auth,
    backup,
    backup_remote,
    dashboard,
    evidence,
    external,
    features,
    graph,
    incidents,
    integrations,
    iocs,
    mfa,
    oidc,
    pdf_templates,
    report_templates,
    reports,
    saml,
    smtp,
    sync_policies,
    tasks,
    templates,
    timeline,
    users,
    version,
)

API_PREFIX = "/api/v1"

application.include_router(auth.router, prefix=API_PREFIX)
application.include_router(api_keys.router, prefix=API_PREFIX)
application.include_router(incidents.router, prefix=API_PREFIX)
application.include_router(timeline.router, prefix=API_PREFIX)
application.include_router(attachments.router, prefix=API_PREFIX)
application.include_router(evidence.router, prefix=API_PREFIX)
application.include_router(iocs.router, prefix=API_PREFIX)
application.include_router(tasks.router, prefix=API_PREFIX)
application.include_router(templates.router, prefix=API_PREFIX)
application.include_router(external.router, prefix=API_PREFIX)
application.include_router(features.router, prefix=API_PREFIX)
# Phase 3
application.include_router(reports.router, prefix=API_PREFIX)
application.include_router(report_templates.router, prefix=API_PREFIX)
application.include_router(sync_policies.router, prefix=API_PREFIX)
application.include_router(ai.router, prefix=API_PREFIX)
# Phase 4
application.include_router(integrations.router, prefix=API_PREFIX)
application.include_router(graph.router, prefix=API_PREFIX)
application.include_router(assets.router, prefix=API_PREFIX)
# Phase 5
application.include_router(users.router, prefix=API_PREFIX)
application.include_router(audit.router, prefix=API_PREFIX)
application.include_router(admin.router, prefix=API_PREFIX)
application.include_router(saml.router, prefix=API_PREFIX)
application.include_router(oidc.router, prefix=API_PREFIX)
# Post-launch additions
application.include_router(pdf_templates.router, prefix=API_PREFIX)
# MFA
application.include_router(mfa.router, prefix=API_PREFIX)
# Dashboard
application.include_router(dashboard.router, prefix=API_PREFIX)
# Backup
application.include_router(backup.router, prefix=API_PREFIX)
application.include_router(backup_remote.router, prefix=API_PREFIX)
application.include_router(smtp.router, prefix=API_PREFIX)
application.include_router(ai_config.router, prefix=API_PREFIX)
application.include_router(version.router, prefix=API_PREFIX)
application.include_router(assistants.router, prefix=API_PREFIX)

from app.mcp_server import app as mcp_app  # noqa: E402

mcp_app.install(application)

# ── Combined ASGI app (Socket.io + FastAPI) ─────────────────────────────────
import socketio as _sio_lib  # noqa: E402

from app.core.real_ip import RealIPMiddleware  # noqa: E402
from app.sio import sio  # noqa: E402

# Outermost, so the rate limiter, audit log and Socket.IO all see the real
# client address instead of the nginx container's (#160).
app = RealIPMiddleware(
    _sio_lib.ASGIApp(sio, other_asgi_app=application),
    trust=settings.TRUST_X_REAL_IP,
)
