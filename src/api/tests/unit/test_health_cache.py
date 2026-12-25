import time
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import _health_cache, app, get_redis_client, get_settings
from app.models import HealthResponse
from app.redis_client import RedisClient


@pytest.mark.parametrize("path", ["/health", "/readyz"])
def test_readiness_uses_cached_unhealthy_response(path: str) -> None:
    # Prepare cached unhealthy response with fresh timestamp
    payload = HealthResponse(
        status="unhealthy",
        redis={"connected": False, "latency_ms": 0},
        timestamp="2025-08-11T00:00:00Z",
    )
    _health_cache.clear()
    _health_cache["payload"] = payload
    _health_cache["status_code"] = 503
    _health_cache["_ts"] = time.monotonic()

    with TestClient(app) as client:
        r = client.get(path)
        assert r.status_code == 503
        assert r.json() == payload.model_dump()


def test_readyz_records_redis_metrics_once() -> None:
    """/readyz records Redis metrics once even when using RedisClient.ping()."""
    _health_cache.clear()
    s = Settings()
    s.redis_enabled = True
    s.redis_host = "test-host"
    s.telemetry_enabled = False

    redis_client = RedisClient("test-host", 10000, s)
    redis_client._client = AsyncMock()
    redis_client._client.ping = AsyncMock(return_value=True)

    app.dependency_overrides[get_settings] = lambda: s
    app.dependency_overrides[get_redis_client] = lambda: redis_client
    try:
        with (
            patch("app.telemetry.record_redis_metrics") as mock_record,
            TestClient(app) as client,
        ):
            r = client.get("/readyz")
            assert r.status_code == 200
            assert mock_record.call_count == 1
            assert mock_record.call_args.kwargs["connected"] is True
            assert mock_record.call_args.kwargs["latency_ms"] >= 0
    finally:
        _health_cache.clear()
        app.dependency_overrides.clear()
