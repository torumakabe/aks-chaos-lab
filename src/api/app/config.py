from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.azd_env import get_azd_env_value


def _default_redis_host() -> str | None:
    """Resolve Redis host lazily from azd env or AZURE_REDIS_HOST."""
    value = get_azd_env_value("AZURE_REDIS_HOST", None)
    return str(value) if value is not None else None


def _default_redis_port() -> int:
    """Resolve Redis port lazily from azd env or AZURE_REDIS_PORT (default 10000)."""
    value = get_azd_env_value("AZURE_REDIS_PORT", "10000")
    return int(value)


def _default_azure_client_id() -> str | None:
    """Resolve Entra ID client ID lazily from azd env or AZURE_CLIENT_ID."""
    value = get_azd_env_value("AZURE_CLIENT_ID", None)
    return str(value) if value is not None else None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        populate_by_name=True,
        extra="ignore",
    )
    # App
    app_port: int = Field(8000, alias="APP_PORT")
    log_level: str = Field("INFO", alias="LOG_LEVEL")

    # Redis
    redis_enabled: bool = Field(False, alias="REDIS_ENABLED")
    redis_cluster_enabled: bool = Field(True, alias="REDIS_CLUSTER_ENABLED")
    redis_ssl: bool = Field(True, alias="REDIS_SSL")
    # Prefer REDIS_HOST env var; fallback lazily to azd env / AZURE_REDIS_HOST
    redis_host: str | None = Field(
        default_factory=_default_redis_host, alias="REDIS_HOST"
    )
    # Azure Managed Redis defaults to 10000/TLS
    redis_port: int = Field(default_factory=_default_redis_port, alias="REDIS_PORT")
    redis_max_connections: int = Field(50, alias="REDIS_MAX_CONNECTIONS")
    redis_socket_timeout: float = Field(3.0, alias="REDIS_SOCKET_TIMEOUT")
    redis_socket_connect_timeout: float = Field(
        3.0, alias="REDIS_SOCKET_CONNECT_TIMEOUT"
    )
    redis_max_retries: int = Field(1, alias="REDIS_MAX_RETRIES")
    redis_backoff_base: float = Field(1.0, alias="REDIS_BACKOFF_BASE")
    redis_backoff_cap: float = Field(3.0, alias="REDIS_BACKOFF_CAP")

    # Entra ID (Workload Identity/UAMI)
    # DefaultAzureCredential selects the target UAMI when AZURE_CLIENT_ID is set
    # In azd environments, AKS Workload Identity injects AZURE_CLIENT_ID into the Pod
    azure_client_id: str | None = Field(
        default_factory=_default_azure_client_id, alias="AZURE_CLIENT_ID"
    )

    # Telemetry
    # OTLP endpoint is configured via OTEL_EXPORTER_OTLP_ENDPOINT env var
    # (auto-injected by AKS Instrumentation CRD or set manually)
    telemetry_enabled: bool = Field(True, alias="TELEMETRY_ENABLED")
    custom_metrics_enabled: bool = Field(True, alias="CUSTOM_METRICS_ENABLED")
    telemetry_sampling_rate: float = Field(0.1, alias="TELEMETRY_SAMPLING_RATE")
    telemetry_export_interval_ms: int = Field(
        30000, alias="TELEMETRY_EXPORT_INTERVAL_MS"
    )
