from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from redis.asyncio.client import Redis
from redis.asyncio.cluster import RedisCluster

from app.config import Settings
from app.redis_client import RedisClient


@pytest.mark.asyncio
async def test_redis_client_not_connected_errors() -> None:
    client = RedisClient(
        "localhost",
        6379,
        Settings(redis_enabled=True, redis_ssl=False),  # ty: ignore[unknown-argument]
    )
    with pytest.raises(RuntimeError):
        await client.get("k")
    with pytest.raises(RuntimeError):
        await client.set("k", "v")
    with pytest.raises(RuntimeError):
        await client.increment("k")
    with pytest.raises(RuntimeError):
        await client.ping()


@patch(
    "app.redis_client.create_from_default_azure_credential", return_value=MagicMock()
)
def test_build_client_uses_redis_cluster_by_default(mock_cred: MagicMock) -> None:
    settings = Settings()
    settings.redis_enabled = True
    settings.redis_ssl = True
    client = RedisClient("example.japaneast.redis.azure.net", 10000, settings)

    built = client._build_client()

    assert isinstance(built, RedisCluster)
    assert built.nodes_manager.address_remap is not None
    assert built.nodes_manager.address_remap(("10.10.2.9", 8502)) == (
        "example.japaneast.redis.azure.net",
        8502,
    )
    mock_cred.assert_called_once_with(("https://redis.azure.com/.default",))


@patch(
    "app.redis_client.create_from_default_azure_credential", return_value=MagicMock()
)
def test_build_client_uses_standalone_when_cluster_disabled(
    mock_cred: MagicMock,
) -> None:
    settings = Settings()
    settings.redis_enabled = True
    settings.redis_cluster_enabled = False
    settings.redis_ssl = False
    client = RedisClient("localhost", 6379, settings)

    built = client._build_client()

    assert isinstance(built, Redis)
    mock_cred.assert_called_once_with(("https://redis.azure.com/.default",))


@pytest.mark.asyncio
async def test_connect_initializes_redis_cluster_before_ping() -> None:
    settings = Settings()
    settings.redis_enabled = True
    settings.redis_ssl = True
    client = RedisClient("example.japaneast.redis.azure.net", 10000, settings)
    fake_cluster = MagicMock(spec=RedisCluster)
    fake_cluster.initialize = AsyncMock(return_value=fake_cluster)
    fake_cluster.ping = AsyncMock(return_value=True)
    fake_cluster.aclose = AsyncMock()

    with patch.object(client, "_build_client", return_value=fake_cluster):
        await client.connect()
        assert await client.ping() is True
        await client.close()

    fake_cluster.initialize.assert_awaited_once()
    assert fake_cluster.ping.await_count == 2
    fake_cluster.aclose.assert_awaited_once()


def test_settings_resolves_env_without_invoking_azd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REDIS_HOST", "env-host.redis.azure.net")
    monkeypatch.setenv("REDIS_PORT", "10001")
    monkeypatch.setenv("AZURE_CLIENT_ID", "env-client-id")

    with patch("app.config.get_azd_env_value") as mock_azd:
        settings = Settings()

    assert settings.redis_host == "env-host.redis.azure.net"
    assert settings.redis_port == 10001
    assert settings.azure_client_id == "env-client-id"
    assert settings.redis_cluster_enabled is True
    mock_azd.assert_not_called()


def test_settings_falls_back_lazily_to_azd_when_env_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REDIS_HOST", raising=False)
    monkeypatch.delenv("REDIS_PORT", raising=False)
    monkeypatch.delenv("AZURE_CLIENT_ID", raising=False)

    values = {
        "AZURE_REDIS_HOST": "azd-host.redis.azure.net",
        "AZURE_REDIS_PORT": "10000",
        "AZURE_CLIENT_ID": "azd-client-id",
    }
    with patch(
        "app.config.get_azd_env_value",
        side_effect=lambda key, default=None: values.get(key, default),
    ) as mock_azd:
        settings = Settings()

    assert settings.redis_host == "azd-host.redis.azure.net"
    assert settings.redis_port == 10000
    assert settings.azure_client_id == "azd-client-id"
    assert mock_azd.call_count == 3
