from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Admin Service"
    app_env: str = "development"
    debug: bool = True

    host: str = "0.0.0.0"
    port: int = 8001

    database_url: str = (
        "postgresql+psycopg://admin_user:admin_pass@localhost:5433/admin_db"
    )

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    jwt_secret: str = Field(
        default="admin-service-development-secret-change-me",
        min_length=32,
    )
    panel_url: str = "http://localhost:5173"
    smtp_host: str = "localhost"
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_from: str = "panel@example.test"
    smtp_starttls: bool = True
    smtp_username: str | None = None
    smtp_password: str | None = None

    jwt_issuer: str = "admin-service"
    jwt_ttl_seconds: int = Field(default=28800, ge=300, le=604800)

    recording_dir: str | None = None
    stt_service_url: str = "http://localhost:8002"
    stt_timeout_seconds: float = Field(default=30.0, gt=0)
    stt_admin_api_key: SecretStr = SecretStr(
        "stt-admin-development-key-change-me-in-production"
    )
    aip_service_url: str | None = None
    aip_timeout_seconds: float = Field(default=180.0, gt=0)
    # Shared secret with the AI Evaluation Service, for the requests in both directions.
    service_token: SecretStr | None = Field(default=None, min_length=32)
    max_upload_size_mb: int = Field(default=25, ge=1)

    @property
    def aip_enabled(self) -> bool:
        return bool(self.aip_service_url and self.aip_service_url.strip())

    @field_validator("aip_service_url", mode="before")
    @classmethod
    def _empty_aip_url_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("service_token", mode="before")
    @classmethod
    def _empty_token_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
