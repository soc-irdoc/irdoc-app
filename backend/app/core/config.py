from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import AnyHttpUrl, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app import source_version


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # App
    APP_NAME: str = "IRDoc"
    BASE_URL: AnyHttpUrl = "http://localhost:3000"  # type: ignore[assignment]
    ALLOW_REGISTRATION: bool = True
    VERSION: str = "dev"
    # Baked into release images at build time (Dockerfile ARG, from the repo's
    # VERSION file). It wins over VERSION, which compose sets to the image
    # *tag* - usually "latest", which says nothing about what is running.
    APP_VERSION: str = ""

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://irp:changeme@db/irp"

    # Redis
    REDIS_URL: str = "redis://redis:6379/0"

    # Security
    SECRET_KEY: str = "CHANGE_ME_generate_with_openssl_rand_hex_32"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    # Unused since 0.1.8: sessions follow the two settings below (#123).
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    # Sign out after this long without user activity...
    SESSION_IDLE_TIMEOUT_MINUTES: int = Field(60, ge=5, le=1440)
    # ...and this long after sign-in, however active. Orgs can override both.
    SESSION_MAX_HOURS: int = Field(12, ge=1, le=720)
    # Secure flag on session cookies (and HSTS). Unset or empty: on when
    # BASE_URL is https, off otherwise (#157). Set true/false to override,
    # e.g. false for a deliberately plain-HTTP install behind an https URL.
    COOKIE_SECURE: bool | None = None
    # Take the client IP from the X-Real-IP header nginx sets (#160). Turn off
    # only if port 8000 is reachable without going through IRDoc's nginx.
    TRUST_X_REAL_IP: bool = True

    # Backups (#149). Dedicated AES-256 key for backup files: 64 hex chars
    # (openssl rand -hex 32). Unset or empty = fall back to the key derived
    # from SECRET_KEY, as before 0.1.10.
    BACKUP_ENCRYPTION_KEY: str = ""
    # Previous SECRET_KEY values, comma-separated, so backups made before a
    # SECRET_KEY rotation can still be decrypted.
    BACKUP_LEGACY_SECRET_KEYS: Annotated[list[str], NoDecode] = []

    # Storage
    STORAGE_BACKEND: Literal["local", "s3", "azure_blob", "gcs"] = "local"
    STORAGE_PATH: str = "/app/storage"

    # License
    LICENSE_KEY: str = ""

    # Webhook
    WEBHOOK_RATE_LIMIT: int = 20
    WEBHOOK_MAX_PAYLOAD_BYTES: int = 65536

    # AI: the provider and model are chosen in Integrations → AI (#207). A key
    # set here is used for that provider when none was entered there.
    ANTHROPIC_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    OLLAMA_BASE_URL: str = "http://ollama:11434"

    # MSSP
    MSSP_MODE: bool = False

    # CORS - defaults to BASE_URL; override for multi-origin setups.
    # NoDecode: pydantic-settings otherwise tries to JSON-parse env values for
    # list-typed fields before our comma-splitting validator below ever runs,
    # which raises SettingsError on a plain "a,b" env var.
    CORS_ORIGINS: Annotated[list[str], NoDecode] = []

    @field_validator("SECRET_KEY")
    @classmethod
    def require_real_secret(cls, v: str) -> str:
        if v == "CHANGE_ME_generate_with_openssl_rand_hex_32" or len(v) < 32:
            raise ValueError(
                "SECRET_KEY must be set to a cryptographically random value "
                "(openssl rand -hex 32). Refusing to start with the default."
            )
        return v

    @field_validator("BACKUP_ENCRYPTION_KEY")
    @classmethod
    def check_backup_key(cls, v: str) -> str:
        v = v.strip()
        if v:
            try:
                raw = bytes.fromhex(v)
            except ValueError:
                raw = b""
            if len(raw) != 32:
                raise ValueError(
                    "BACKUP_ENCRYPTION_KEY must be 64 hex characters (openssl rand -hex 32), or empty."
                )
        return v.lower()

    @field_validator("BACKUP_LEGACY_SECRET_KEYS", mode="before")
    @classmethod
    def parse_legacy_keys(cls, v: str | list[str] | None) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            return [k.strip() for k in v.split(",") if k.strip()]
        return v

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors(cls, v: str | list[str]) -> list[str]:
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    @field_validator("COOKIE_SECURE", mode="before")
    @classmethod
    def _empty_cookie_secure_means_derive(cls, v):
        # Prod compose always injects the key; an empty value means "not set".
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @model_validator(mode="after")
    def _derive_cookie_secure(self) -> "Settings":
        if self.COOKIE_SECURE is None:
            self.COOKIE_SECURE = str(self.BASE_URL).lower().startswith("https://")
        return self

    @model_validator(mode="after")
    def _prefer_baked_version(self) -> "Settings":
        # Same order as app.resolve_version()
        self.VERSION = self.APP_VERSION or source_version() or self.VERSION
        return self

    def get_cors_origins(self) -> list[str]:
        if self.CORS_ORIGINS:
            return self.CORS_ORIGINS
        # No explicit override: allow BASE_URL plus the same host reached via
        # localhost/127.0.0.1 on the same port. Analysts routinely test a fresh
        # install through localhost before BASE_URL's hostname/DNS is wired up -
        # WebSocket handshakes always send Origin (unlike same-origin polling
        # GETs), so without this the socket silently 403s while the rest of the
        # app works fine.
        base = str(self.BASE_URL).rstrip("/")
        parsed = urlparse(base)
        port_suffix = f":{parsed.port}" if parsed.port else ""
        origins = [base]
        for host in ("localhost", "127.0.0.1"):
            candidate = f"{parsed.scheme}://{host}{port_suffix}"
            if candidate not in origins:
                origins.append(candidate)
        return origins


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
