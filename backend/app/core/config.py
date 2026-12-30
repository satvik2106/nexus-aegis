from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings come from NEXUS_* variables so unrelated shell secrets are never picked up."""

    model_config = SettingsConfigDict(env_prefix="NEXUS_", env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str  # runtime role, subject to row-level security
    migration_database_url: str | None = None  # owner role, used only by Alembic
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret: SecretStr
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    reset_token_minutes: int = 30

    web_origin: str = "http://localhost:3000"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    mail_from: str = "no-reply@nexus-aegis.local"

    sim_token: SecretStr | None = None  # shared secret for the local simulator
    sim_url_template: str = "http://sim-{key}:8080"
    collect_interval_seconds: float = 2.0
    telemetry_retention_hours: int = 6
    detect_interval_seconds: float = 10.0
    auto_investigate: bool = True  # start an agent investigation when an incident opens

    # Agent reasoning provider. "deterministic" needs no key and is the default; "anthropic" uses Claude.
    llm_provider: Literal["deterministic", "anthropic"] = "deterministic"
    anthropic_api_key: SecretStr | None = None
    llm_model: str = "claude-opus-5-6"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_timeout_seconds: float = 120.0

    sandbox_url: str | None = None  # the sandbox runner; code is never executed without it
    sandbox_token: SecretStr | None = None
    otlp_endpoint: str | None = None  # e.g. http://otel-collector:4318; traces and logs are off without it
    opa_url: str | None = None  # e.g. http://opa:8181; when set, OPA decides remediation policy
    public_url: str = "http://localhost:3000"  # where the MCP endpoint is reachable, for token metadata

    @field_validator("anthropic_api_key", "sandbox_token", mode="before")
    def empty_is_unset(cls, value):
        return value or None

    @field_validator("jwt_secret")
    @classmethod
    def strong_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("NEXUS_JWT_SECRET must be at least 32 characters")
        return value

    @property
    def cookie_secure(self) -> bool:
        return self.web_origin.startswith("https://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
