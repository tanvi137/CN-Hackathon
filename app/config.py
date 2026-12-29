import math
import secrets
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", hide_input_in_errors=True)
    DATABASE_URL: str = "sqlite:///./hidden_scroll.db"
    SECRET_KEY: str = secrets.token_urlsafe(48)
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24
    ENVIRONMENT: str = "development"
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:5174,http://localhost:5175,http://localhost:3000"
    REDIS_URL: str | None = None
    LOGIN_IP_LIMIT: int = 5
    LOGIN_ACCOUNT_LIMIT: int = 5
    REGISTER_IP_LIMIT: int = 3
    UPLOAD_USER_LIMIT: int = 10
    UPLOAD_IP_LIMIT: int = 30
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    UPLOAD_STORAGE_BACKEND: str = "local"
    DOCUMENT_STORAGE_DISABLED: bool = False
    STUDIO_TEXT_UPLOADS_ENABLED: bool = False
    UPLOAD_STORAGE_PATH: str = "uploads/scroll_docs"
    S3_BUCKET: str | None = None
    S3_REGION: str | None = None
    S3_ENDPOINT_URL: str | None = None
    S3_PREFIX: str = "submission-documents"
    S3_CONNECT_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0, le=60)
    S3_READ_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0, le=300)
    S3_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=5)
    MALWARE_SCANNER: str = "disabled"
    CLAMAV_HOST: str | None = None
    CLAMAV_PORT: int = 3310
    CLAMAV_SCAN_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0, le=300)
    DB_TLS_VERIFY: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT_SECONDS: int = 30
    # Optional generic SMTP settings. No provider is selected or required.
    SMTP_HOST: str | None = None
    SMTP_PORT: int = Field(default=587, ge=1, le=65535)
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    SMTP_STARTTLS: bool = True
    EMAIL_FROM: str | None = None
    PUBLIC_APP_URL: str | None = None
    # Studio AI remains unconfigured until a provider and privacy policy are approved.
    STUDIO_AI_PROVIDER: str | None = None
    STUDIO_AI_MODEL: str | None = None
    STUDIO_AI_API_KEY: SecretStr | None = None
    STUDIO_AI_BASE_URL: str | None = None
    STUDIO_AI_TIMEOUT_SECONDS: float = Field(default=45.0, gt=0, le=120)

    @field_validator("ACCESS_TOKEN_EXPIRE_MINUTES")
    @classmethod
    def positive_token_lifetime(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("ACCESS_TOKEN_EXPIRE_MINUTES must be positive")
        return value

    @field_validator("SECRET_KEY")
    @classmethod
    def nonempty_secret(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("SECRET_KEY must not be empty")
        return value

    @field_validator("S3_ENDPOINT_URL")
    @classmethod
    def validate_s3_endpoint_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value or value != value.strip() or any(ord(char) < 33 for char in value):
            raise ValueError("S3_ENDPOINT_URL must be a valid HTTP or HTTPS URL")
        try:
            parsed = urlsplit(value)
            # Accessing .port validates malformed and out-of-range port syntax.
            port = parsed.port
        except ValueError:
            raise ValueError("S3_ENDPOINT_URL must be a valid HTTP or HTTPS URL") from None
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError("S3_ENDPOINT_URL must be a valid HTTP or HTTPS URL without credentials")
        return value

    @field_validator("STUDIO_AI_BASE_URL")
    @classmethod
    def validate_studio_ai_base_url(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return value
        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError:
            raise ValueError("STUDIO_AI_BASE_URL must be a valid HTTP or HTTPS URL") from None
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError("STUDIO_AI_BASE_URL must be a valid HTTP or HTTPS URL without credentials")
        return value.rstrip("/")

    @field_validator("ALGORITHM")
    @classmethod
    def supported_algorithm(cls, value: str) -> str:
        if value != "HS256":
            raise ValueError("Only HS256 JWT signing is supported")
        return value

    @model_validator(mode="after")
    def validate_production_settings(self):
        environment = self.ENVIRONMENT.lower()
        if environment not in {"development", "test", "production"}:
            raise ValueError("ENVIRONMENT must be development, test, or production")
        if not math.isfinite(self.S3_CONNECT_TIMEOUT_SECONDS) or not 0 < self.S3_CONNECT_TIMEOUT_SECONDS <= 60:
            raise ValueError("S3_CONNECT_TIMEOUT_SECONDS must be greater than 0 and at most 60")
        if not math.isfinite(self.S3_READ_TIMEOUT_SECONDS) or not 0 < self.S3_READ_TIMEOUT_SECONDS <= 300:
            raise ValueError("S3_READ_TIMEOUT_SECONDS must be greater than 0 and at most 300")
        if not 1 <= self.S3_MAX_ATTEMPTS <= 5:
            raise ValueError("S3_MAX_ATTEMPTS must be between 1 and 5")
        if not math.isfinite(self.CLAMAV_SCAN_TIMEOUT_SECONDS) or not 0 < self.CLAMAV_SCAN_TIMEOUT_SECONDS <= 300:
            raise ValueError("CLAMAV_SCAN_TIMEOUT_SECONDS must be greater than 0 and at most 300")
        if self.S3_ENDPOINT_URL and urlsplit(self.S3_ENDPOINT_URL).scheme == "http":
            if environment == "production":
                raise ValueError("Production S3_ENDPOINT_URL must use HTTPS")
            if environment not in {"development", "test"} or "ENVIRONMENT" not in self.model_fields_set:
                raise ValueError("HTTP S3_ENDPOINT_URL requires explicit development or test mode")
        if environment == "production":
            if "ENVIRONMENT" not in self.model_fields_set:
                raise ValueError("Production requires ENVIRONMENT=production explicitly")
            if "DATABASE_URL" not in self.model_fields_set:
                raise ValueError("Production requires DATABASE_URL to be explicitly configured")
            if "SECRET_KEY" not in self.model_fields_set or len(self.SECRET_KEY) < 32:
                raise ValueError("Production requires SECRET_KEY with at least 32 characters")
            if len(set(self.SECRET_KEY)) < 16 or any(
                marker in self.SECRET_KEY.lower()
                for marker in ("replace", "change-me", "example", "password", "development")
            ):
                raise ValueError("Production SECRET_KEY is too weak or appears to be a placeholder")
            if "ACCESS_TOKEN_EXPIRE_MINUTES" not in self.model_fields_set:
                raise ValueError("Production requires ACCESS_TOKEN_EXPIRE_MINUTES to be explicitly configured")
            if "REDIS_URL" not in self.model_fields_set or not self.REDIS_URL:
                raise ValueError("Production requires REDIS_URL for shared rate limiting")
            if not self.REDIS_URL.startswith("rediss://"):
                raise ValueError("Production REDIS_URL must use TLS (rediss://)")
            if "UPLOAD_STORAGE_BACKEND" not in self.model_fields_set:
                raise ValueError("Production requires explicit UPLOAD_STORAGE_BACKEND")
            if not self.DOCUMENT_STORAGE_DISABLED and ("MALWARE_SCANNER" not in self.model_fields_set or self.MALWARE_SCANNER != "clamav"):
                raise ValueError("Production requires MALWARE_SCANNER=clamav")
            if not self.DOCUMENT_STORAGE_DISABLED and ("CLAMAV_HOST" not in self.model_fields_set or not self.CLAMAV_HOST):
                raise ValueError("Production requires CLAMAV_HOST")
            if not self.DOCUMENT_STORAGE_DISABLED and self.UPLOAD_STORAGE_BACKEND == "s3" and not self.S3_BUCKET:
                raise ValueError("S3_BUCKET is required for S3 upload storage")
            if not self.DOCUMENT_STORAGE_DISABLED and self.UPLOAD_STORAGE_BACKEND == "local" and not self.UPLOAD_STORAGE_PATH:
                raise ValueError("UPLOAD_STORAGE_PATH is required for local upload storage")
            if not self.DOCUMENT_STORAGE_DISABLED and self.UPLOAD_STORAGE_BACKEND == "local" and "UPLOAD_STORAGE_PATH" not in self.model_fields_set:
                raise ValueError("Production requires an explicit UPLOAD_STORAGE_PATH")
            if self.UPLOAD_STORAGE_BACKEND not in {"local", "s3"}:
                raise ValueError("UPLOAD_STORAGE_BACKEND must be local or s3")
            if not self.DOCUMENT_STORAGE_DISABLED and self.UPLOAD_STORAGE_BACKEND == "s3" and (not self.S3_REGION or "S3_REGION" not in self.model_fields_set):
                raise ValueError("S3_REGION must be explicitly configured for S3 storage")
            if "CORS_ORIGINS" not in self.model_fields_set:
                raise ValueError("Production requires CORS_ORIGINS to be explicitly configured")
            if self.STUDIO_AI_BASE_URL and urlsplit(self.STUDIO_AI_BASE_URL).scheme != "https":
                raise ValueError("Production STUDIO_AI_BASE_URL must use HTTPS")
            origins = self.cors_origins
            if not origins:
                raise ValueError("Production requires explicit CORS_ORIGINS")
            if any("*" in origin for origin in origins):
                raise ValueError("Wildcard CORS origins are not allowed in production")
            for origin in origins:
                parsed_origin = urlsplit(origin)
                if (
                    parsed_origin.scheme != "https"
                    or not parsed_origin.netloc
                    or parsed_origin.path not in {"", "/"}
                    or parsed_origin.query
                    or parsed_origin.fragment
                    or parsed_origin.username
                    or parsed_origin.password
                ):
                    raise ValueError("Production CORS_ORIGINS must contain exact HTTPS origins")
        else:
            database_url = urlsplit(self.DATABASE_URL)
            database_name = database_url.path.rsplit("/", 1)[-1]
            if database_name.lower() == "hidden_scroll":
                raise ValueError("The production hidden_scroll database cannot be used outside production mode")
            if database_url.scheme.startswith("mysql") and "ENVIRONMENT" not in self.model_fields_set:
                raise ValueError("Explicit ENVIRONMENT is required when configuring a MySQL database")
        if min(self.LOGIN_IP_LIMIT, self.LOGIN_ACCOUNT_LIMIT, self.REGISTER_IP_LIMIT,
               self.UPLOAD_USER_LIMIT, self.UPLOAD_IP_LIMIT, self.RATE_LIMIT_WINDOW_SECONDS,
               self.DB_POOL_SIZE, self.DB_POOL_TIMEOUT_SECONDS) < 1 or self.DB_MAX_OVERFLOW < 0:
            raise ValueError("Rate-limit and database-pool settings must be positive")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

settings = Settings()
