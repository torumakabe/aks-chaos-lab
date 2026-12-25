"""Main FastAPI application module (no chaos API)."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from opentelemetry import trace

from app.config import Settings
from app.models import ErrorResponse, HealthResponse, LivenessResponse, MainResponse
from app.redis_client import RedisClient
from app.telemetry import (
    decrement_active_requests,
    increment_active_requests,
    record_span_error,
    setup_telemetry,
    shutdown_telemetry,
)


# Global instances
def _load_settings() -> Settings:
    """Build Settings from environment variables.

    pydantic-settings reads env vars at construction time.
    """
    return Settings()


settings: Settings = _load_settings()

# Health check cache (5-second TTL to reduce Redis load)
# Cache both payload and HTTP status code to preserve semantics for unhealthy.
# Exposed on app.state.health_cache and kept as a module reference for tests.
_health_cache: dict[str, Any] = {}
_HEALTH_CACHE_TTL = 5.0  # seconds
_PROBE_EXCLUDED_PATHS = frozenset(("/health", "/livez", "/readyz"))


def _get_health_cache(request: Request) -> dict[str, Any]:
    """Return health cache dict from app.state, falling back to module cache."""
    state_cache = getattr(getattr(request.app, "state", None), "health_cache", None)
    if isinstance(state_cache, dict):
        return state_cache
    return _health_cache


def _is_health_cache_valid(cache: dict[str, Any]) -> bool:
    ts: float | None = (
        cache.get("_ts") if isinstance(cache.get("_ts"), int | float) else None
    )
    if ts is None:
        return False
    elapsed: float = monotonic() - float(ts)
    return elapsed < _HEALTH_CACHE_TTL


def _update_health_cache(
    cache: dict[str, Any], resp: HealthResponse, status_code: int
) -> None:
    cache["payload"] = resp
    cache["status_code"] = status_code
    cache["_ts"] = monotonic()


# --- Dependency Injection providers ---
# Override these via app.dependency_overrides in tests.


def get_settings(request: Request) -> Settings:
    """Return runtime Settings, preferring app.state if available."""
    state_settings = getattr(getattr(request.app, "state", None), "settings", None)
    if isinstance(state_settings, Settings):
        return state_settings
    return settings


def get_redis_client(request: Request) -> RedisClient | None:
    """Return RedisClient from app.state if initialized."""
    return getattr(getattr(request.app, "state", None), "redis_client", None)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application lifespan with graceful startup and shutdown.

    This function handles:
    - Initializing Redis connection
    - Proper cleanup of resources during shutdown

    Note: Uvicorn automatically handles SIGINT/SIGTERM signals for graceful shutdown.
    """
    runtime_settings: Settings = getattr(app.state, "settings", settings)
    logging.basicConfig(
        level=getattr(logging, runtime_settings.log_level.upper()),
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    logger = logging.getLogger(__name__)
    logger.info("Starting AKS Chaos Lab")

    # Setup Redis
    client: RedisClient | None = None
    if runtime_settings.redis_enabled and runtime_settings.redis_host:
        logger.info(
            "Setting up Redis client for %s:%s",
            runtime_settings.redis_host,
            runtime_settings.redis_port,
        )
        client = RedisClient(
            runtime_settings.redis_host, runtime_settings.redis_port, runtime_settings
        )
        try:
            await client.connect()
            logger.info("Successfully connected to Redis at startup")
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to connect to Redis at startup: %s", e)

    # Expose runtime dependencies via app.state
    with suppress(Exception):
        app.state.settings = runtime_settings
        app.state.redis_client = client
        app.state.health_cache = _health_cache
        app.state.request_counter = 0

    yield

    logger.info("Shutting down AKS Chaos Lab")

    # Clean up Redis connection
    if client:
        logger.info("Closing Redis connection")
        await client.close()

    with suppress(Exception):
        app.state.redis_client = None

    logger.info("Application shutdown complete")
    # Flush OTLP logs pipeline so the final shutdown logs are exported before
    # the process exits (BatchLogRecordProcessor would otherwise queue them).
    with suppress(Exception):
        shutdown_telemetry()


app = FastAPI(title="AKS Chaos Lab", lifespan=lifespan)
app.state.settings = settings
app.state.redis_client = None
app.state.health_cache = _health_cache
app.state.request_counter = 0
setup_telemetry(app, settings=settings)


def _is_active_requests_excluded(path: str) -> bool:
    """Return True if the path should be excluded from active_requests counting.

    Probe endpoint は kubelet / 外形監視由来でアプリの inflight 概念から
    外したいため除外する。FastAPIInstrumentor の excluded_urls と意味的に
    揃える (Settings 化は過剰)。
    """
    return path in _PROBE_EXCLUDED_PATHS


@app.middleware("http")
async def active_requests_middleware(request: Request, call_next):
    """Track in-flight HTTP requests for the chaos_app.active_requests gauge.

    increment は /health 以外で行い、レスポンス完了 (例外含む) で decrement
    する。``incremented`` フラグで increment/decrement のペアリングを保証し、
    例外時の double decrement や excluded path での誤 decrement を防ぐ。
    """
    incremented = False
    if not _is_active_requests_excluded(request.url.path):
        increment_active_requests()
        incremented = True
    try:
        return await call_next(request)
    finally:
        if incremented:
            decrement_active_requests()


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    """Ensure X-Request-ID is present and propagate to response and tracing.

    - If header is absent, generate a UUIDv4.
    - Store into request.state for handlers, echo in response header.
    - Annotate current span attribute for correlation.
    """
    req_id = request.headers.get("X-Request-ID") or str(uuid4())
    # Expose to handlers
    with suppress(Exception):
        request.state.request_id = req_id

    # Attach to current span if present
    with suppress(Exception):
        span = trace.get_current_span()
        if span and span.is_recording():
            span.set_attribute("http.request_id", req_id)

    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:  # noqa: D401
    """Handle all uncaught exceptions with standardized error response."""
    logging.getLogger(__name__).exception("Unhandled exception: %s", exc)
    record_span_error(exc)
    runtime_settings = get_settings(request)
    error_response = ErrorResponse(
        error="Internal Server Error",
        detail=str(exc) if runtime_settings.log_level.upper() == "DEBUG" else None,
        timestamp=datetime.now(UTC).isoformat(),
        request_id=getattr(getattr(request, "state", object()), "request_id", None)
        or request.headers.get("X-Request-ID"),
    )
    return JSONResponse(
        status_code=500, content=error_response.model_dump(exclude_none=True)
    )


@app.get("/", response_model=MainResponse)
async def root(
    request: Request,
    runtime_settings: Settings = Depends(get_settings),
    client: RedisClient | None = Depends(get_redis_client),
) -> MainResponse | JSONResponse:
    """Return main response with optional Redis data."""
    timestamp = datetime.now(UTC).isoformat()
    redis_data: str | None = "Redis unavailable"
    redis_error: str | None = None

    if client and runtime_settings.redis_enabled:
        try:
            key = "chaos_lab:data:sample"
            val = await client.get(key)
            if not val:
                val = f"Data created at {timestamp}"
                await client.set(key, val)
            redis_data = val
            # Reduce Redis ops: increment every 10th request deterministically
            counter = int(getattr(request.app.state, "request_counter", 0)) + 1
            request.app.state.request_counter = counter
            if counter % 10 == 0:
                await client.increment("chaos_lab:counter:requests")
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).error("Redis operation failed: %s", e)
            redis_error = str(e)

    # Emit custom metrics (best-effort)
    with suppress(Exception):
        from app.telemetry import (
            record_redis_status_only,
        )  # local import to avoid cycles

        connected = (
            client is not None
            and redis_error is None
            and runtime_settings.redis_enabled
        )
        # latency 未測定パスのため status のみ更新 (histogram に 0ms 偽値を入れない)
        record_redis_status_only(connected=connected)

    if runtime_settings.redis_enabled and redis_error:
        detail = (
            f"Redis operation failed: {redis_error}"
            if runtime_settings.log_level.upper() == "DEBUG"
            else "Redis operation failed"
        )
        error_response = ErrorResponse(
            error="Service Unavailable",
            detail=detail,
            timestamp=timestamp,
            request_id=getattr(getattr(request, "state", object()), "request_id", None)
            or request.headers.get("X-Request-ID"),
        )
        return JSONResponse(
            status_code=503, content=error_response.model_dump(exclude_none=True)
        )

    return MainResponse(
        message="Hello from AKS Chaos Lab",
        redis_data=redis_data,
        timestamp=timestamp,
    )


@app.get("/livez", response_model=LivenessResponse)
async def livez() -> LivenessResponse:
    """Return shallow liveness status without checking external dependencies."""
    return LivenessResponse(status="alive", timestamp=datetime.now(UTC).isoformat())


@app.get("/readyz", response_model=HealthResponse)
@app.get("/health", response_model=HealthResponse)
async def health(
    request: Request,
    runtime_settings: Settings = Depends(get_settings),
    client: RedisClient | None = Depends(get_redis_client),
) -> HealthResponse | JSONResponse:
    """Return readiness status including Redis connectivity."""
    health_cache = _get_health_cache(request)
    if _is_health_cache_valid(health_cache) and isinstance(
        health_cache.get("payload"), HealthResponse
    ):
        cached_resp = health_cache["payload"]
        assert isinstance(cached_resp, HealthResponse)
        cached_code = int(health_cache.get("status_code") or 200)
        if cached_code != 200:
            return JSONResponse(
                status_code=cached_code, content=cached_resp.model_dump()
            )
        return cached_resp

    redis_connected = False
    redis_latency_ms = 0

    # If Redis is disabled or host is unset, skip connection and treat as healthy
    if not runtime_settings.redis_enabled or not runtime_settings.redis_host:
        status = "healthy"
        resp = HealthResponse(
            status=status,
            redis={"connected": False, "latency_ms": 0},
            timestamp=datetime.now(UTC).isoformat(),
        )
        with suppress(Exception):
            from app.telemetry import record_redis_status_only

            record_redis_status_only(connected=False)
        _update_health_cache(health_cache, resp, 200)
        return resp

    if client and runtime_settings.redis_enabled:
        try:
            start = monotonic()
            await client.ping()
            end = monotonic()
            redis_connected = True
            redis_latency_ms = int((end - start) * 1000)
        except Exception:
            redis_connected = False

    status = "healthy" if redis_connected else "unhealthy"
    resp = HealthResponse(
        status=status,
        redis={"connected": redis_connected, "latency_ms": redis_latency_ms},
        timestamp=datetime.now(UTC).isoformat(),
    )
    code = 200 if status == "healthy" else 503
    # Emit custom metrics with measured latency
    with suppress(Exception):
        from app.telemetry import record_redis_metrics

        record_redis_metrics(connected=redis_connected, latency_ms=redis_latency_ms)
    _update_health_cache(health_cache, resp, code)
    if code != 200:
        return JSONResponse(status_code=code, content=resp.model_dump())
    return resp
