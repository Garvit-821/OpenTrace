"""Runtime configuration from environment variables (`.env.example` documents each one)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    env: str = Field("development", alias="OPENTRACE_ENV")
    base_url: str = Field("http://localhost:8000", alias="OPENTRACE_BASE_URL")
    secret_key: SecretStr = Field(SecretStr(""), alias="OPENTRACE_SECRET_KEY")
    bootstrap_token: SecretStr | None = Field(None, alias="OPENTRACE_BOOTSTRAP_TOKEN")
    database_url: str = Field("postgresql+psycopg://opentrace@127.0.0.1:54329/opentrace", alias="DATABASE_URL")
    redis_url: str = Field("redis://127.0.0.1:63799/0", alias="REDIS_URL")
    storage_backend: str = Field("local", alias="OPENTRACE_STORAGE_BACKEND")
    storage_path: Path = Field(Path(".local/artifacts"), alias="OPENTRACE_STORAGE_PATH")
    content_capture_default: bool = Field(False, alias="OPENTRACE_CONTENT_CAPTURE_DEFAULT")
    max_upload_bytes: int = Field(100 * 1024 * 1024, alias="OPENTRACE_MAX_UPLOAD_BYTES")
    worker_concurrency: int = Field(1, alias="OPENTRACE_WORKER_CONCURRENCY")
    log_level: str = Field("INFO", alias="OPENTRACE_LOG_LEVEL")
    # Development aid only: exception messages can quote prompts, outputs or dataset rows.
    log_exception_messages: bool = Field(False, alias="OPENTRACE_LOG_EXCEPTION_MESSAGES")
    cookie_secure: bool | None = Field(None, alias="OPENTRACE_COOKIE_SECURE")
    web_dist: Path | None = Field(None, alias="OPENTRACE_WEB_DIST")
    dependency_timeout_seconds: float = Field(2.0, alias="OPENTRACE_DEPENDENCY_TIMEOUT_SECONDS")
    egress_allowlist: str = Field("", alias="OPENTRACE_EGRESS_ALLOWLIST")

    @property
    def secure_cookies(self) -> bool:
        """Secure cookies unless explicitly disabled or serving plain HTTP on localhost (D-015)."""
        if self.cookie_secure is not None:
            return self.cookie_secure
        url = urlparse(self.base_url)
        return not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})


@lru_cache
def get_settings() -> Settings:
    return Settings()
