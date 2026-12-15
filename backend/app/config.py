import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEVELOPMENT_ENVIRONMENTS = frozenset({"development", "test"})


class Settings(BaseSettings):
    app_name: str = "SkillBridge AI"
    environment: str = "development"
    llm_provider: str = "mock"
    aws_region: str | None = None
    bedrock_model_id: str | None = None
    bedrock_max_attempts: int = Field(default=1, ge=1, le=1)
    bedrock_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    bedrock_max_output_tokens: int = Field(default=4096, ge=1)
    bedrock_temperature: float | None = Field(
        default=0, ge=0, le=1, allow_inf_nan=False
    )
    # One bounded repair attempt for a rejected structured generation.  The
    # repair is a separate provider call; validation is never relaxed and no new
    # evidence is introduced.
    llm_repair_enabled: bool = True
    embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    embedding_dimensions: Literal[256, 512, 1024] = 1024
    embedding_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    embedding_live_execution_enabled: bool = False
    embedding_max_chunks_per_operation: int = Field(default=20, ge=1)
    max_upload_size_mb: int = Field(default=10, ge=1)
    max_pdf_pages: int = Field(default=100, ge=1)
    max_docx_expanded_size_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    max_docx_entry_size_bytes: int = Field(default=10 * 1024 * 1024, ge=1)
    max_docx_archive_entries: int = Field(default=1000, ge=1)
    max_extracted_text_chars: int = Field(default=1_000_000, ge=1)
    chunk_target_size: int = Field(default=450, ge=1)
    chunk_overlap: int = Field(default=60, ge=0)
    chunk_max_size: int = Field(default=600, ge=1)
    chunk_min_size: int = Field(default=80, ge=1)
    chunk_max_characters: int = Field(default=900, ge=1)
    chunker_version: str = "structure-recursive-v1"
    cors_origins: str = "http://localhost:5173"
    trusted_proxy_ips: str = ""
    max_request_size_mb: int = Field(default=12, ge=1)
    # Per-owner/per-IP sliding-window guard for expensive routes.  Zero disables
    # a category; the shared Redis store is required in production.
    rate_limit_per_minute: int = Field(default=0, ge=0)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_upload_per_minute: int = Field(default=0, ge=0)
    rate_limit_analysis_per_minute: int = Field(default=0, ge=0)
    rate_limit_chat_per_minute: int = Field(default=0, ge=0)
    rate_limit_anonymous_per_minute: int = Field(default=0, ge=0)
    redis_url: SecretStr | None = None
    redis_timeout_seconds: float = Field(default=2, gt=0, allow_inf_nan=False)
    data_dir: str = "data"
    database_url: SecretStr | None = None
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    database_pool_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    database_pool_recycle_seconds: int = Field(default=1800, ge=1)
    # Standards-based OIDC authentication.  The provider stays neutral: any
    # issuer exposing a JWKS endpoint can be configured.  "auto" detects an
    # Amazon Cognito issuer; "cognito" and "generic" force the validation mode.
    oidc_provider: Literal["auto", "generic", "cognito"] = "auto"
    oidc_issuer: str | None = None
    # Generic OIDC audience.  Never reinterpreted as a Cognito client id.
    oidc_audience: str | None = None
    # Cognito app client id used to validate the access token's client_id claim.
    oidc_client_id: str | None = None
    oidc_jwks_uri: str | None = None
    oidc_algorithms: str = "RS256,ES256"
    oidc_jwks_cache_seconds: int = Field(default=300, ge=1, le=86400)
    oidc_http_timeout_seconds: float = Field(default=5, gt=0, allow_inf_nan=False)
    oidc_leeway_seconds: int = Field(default=30, ge=0, le=300)
    # Spoofable loopback identity is only honoured in development/test.
    development_identity_enabled: bool = True
    postgres_integration_test_enabled: bool = False
    postgres_integration_test_database_url: SecretStr | None = None
    postgres_integration_test_allow_migrations: bool = False
    document_store: Literal["memory", "postgres"] = "memory"
    retrieval_mode: Literal["lexical", "hybrid"] = "lexical"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("embedding_dimensions", mode="before")
    @classmethod
    def parse_embedding_dimensions(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                return int(value)
            except ValueError:
                return value
        return value

    @model_validator(mode="before")
    @classmethod
    def protect_database_urls(cls, values: object) -> object:
        if isinstance(values, dict):
            for name in (
                "database_url",
                "postgres_integration_test_database_url",
            ):
                database_url = values.get(name)
                if isinstance(database_url, str):
                    values[name] = SecretStr(database_url)
                elif database_url is not None and not isinstance(
                    database_url, SecretStr
                ):
                    values[name] = []
        return values

    @model_validator(mode="after")
    def validate_chunking(self) -> "Settings":
        if (
            self.chunk_overlap >= self.chunk_max_size
            or self.chunk_overlap >= self.chunk_target_size
            or self.chunk_target_size > self.chunk_max_size
            or self.chunk_min_size > self.chunk_max_size
            or self.chunk_min_size > self.chunk_target_size
            or not self.chunker_version.strip()
        ):
            raise ValueError("Invalid chunking configuration.")
        return self

    @model_validator(mode="after")
    def validate_hybrid_retrieval(self) -> "Settings":
        if self.retrieval_mode == "hybrid" and (
            self.document_store != "postgres"
            or not self.embedding_live_execution_enabled
        ):
            raise ValueError(
                "Hybrid retrieval requires DOCUMENT_STORE=postgres and "
                "EMBEDDING_LIVE_EXECUTION_ENABLED=true."
            )
        return self

    @property
    def allowed_origins(self) -> list[str]:
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]

    @property
    def allowed_oidc_algorithms(self) -> list[str]:
        return [
            algorithm.strip()
            for algorithm in self.oidc_algorithms.split(",")
            if algorithm.strip()
        ]

    @property
    def trusted_proxies(self) -> frozenset[str]:
        return frozenset(
            entry.strip() for entry in self.trusted_proxy_ips.split(",") if entry.strip()
        )

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    @property
    def development_identity_active(self) -> bool:
        """Development identity is never available outside development/test."""
        return (
            self.development_identity_enabled
            and self.environment.strip().lower() in _DEVELOPMENT_ENVIRONMENTS
        )

    @property
    def oidc_provider_mode(self) -> Literal["generic", "cognito"]:
        """Resolve the configured provider without guessing a client id."""
        if self.oidc_provider == "cognito":
            return "cognito"
        if self.oidc_provider == "generic":
            return "generic"
        issuer = (self.oidc_issuer or "").strip()
        if re.match(
            r"^https://cognito-idp\.[a-z0-9-]+\.amazonaws\.com/[^/]+/?$", issuer
        ):
            return "cognito"
        return "generic"

    @property
    def oidc_configured(self) -> bool:
        if not (self.oidc_issuer and self.oidc_jwks_uri):
            return False
        if self.oidc_provider_mode == "cognito":
            # Cognito access tokens carry client_id, not aud.  An explicitly
            # configured client id is required; OIDC_AUDIENCE is not a fallback.
            return bool((self.oidc_client_id or "").strip())
        return bool((self.oidc_audience or "").strip())

    def rate_limit_for(self, category: str) -> int:
        """Resolve a category limit, falling back to the shared default."""
        category_limits = {
            "upload": self.rate_limit_upload_per_minute,
            "analysis": self.rate_limit_analysis_per_minute,
            "chat": self.rate_limit_chat_per_minute,
            "anonymous": self.rate_limit_anonymous_per_minute,
        }
        return category_limits.get(category, 0) or self.rate_limit_per_minute


def validate_production_settings(settings: Settings) -> None:
    """Fail startup when a production deployment is missing security controls.

    Development and test environments stay permissive so the local demo and the
    offline test suite keep working without an identity provider or Redis.
    """
    if not settings.is_production:
        return
    problems: list[str] = []
    if settings.llm_provider.strip().lower() == "mock":
        problems.append("LLM_PROVIDER must be a live provider in production")
    if settings.document_store != "postgres":
        problems.append("DOCUMENT_STORE must be postgres")
    if settings.database_url is None or not settings.database_url.get_secret_value().strip():
        problems.append("DATABASE_URL is required")
    if settings.redis_url is None or not settings.redis_url.get_secret_value().strip():
        problems.append("REDIS_URL is required")
    if settings.development_identity_enabled:
        problems.append("DEVELOPMENT_IDENTITY_ENABLED must be false")
    if not settings.oidc_configured:
        if settings.oidc_provider_mode == "cognito":
            problems.append(
                "OIDC_ISSUER, OIDC_CLIENT_ID and OIDC_JWKS_URI are required for Cognito"
            )
        else:
            problems.append(
                "OIDC_ISSUER, OIDC_AUDIENCE and OIDC_JWKS_URI are required for generic OIDC"
            )
    elif not (settings.oidc_issuer or "").startswith("https://") or not (
        settings.oidc_jwks_uri or ""
    ).startswith("https://"):
        problems.append("OIDC_ISSUER and OIDC_JWKS_URI must use HTTPS")
    if settings.max_request_size_mb <= settings.max_upload_size_mb:
        problems.append("MAX_REQUEST_SIZE_MB must exceed MAX_UPLOAD_SIZE_MB")
    if not settings.allowed_oidc_algorithms or any(
        algorithm.lower() == "none" or algorithm.startswith("HS")
        for algorithm in settings.allowed_oidc_algorithms
    ):
        problems.append("OIDC_ALGORITHMS must list asymmetric signing algorithms only")
    origins = settings.allowed_origins
    if not origins:
        problems.append("CORS_ORIGINS must contain explicit allowed origins")
    if any(origin == "*" or origin.startswith("http://") for origin in origins):
        problems.append("CORS_ORIGINS must be an explicit HTTPS allowlist")
    for category in ("upload", "analysis", "chat", "anonymous"):
        if settings.rate_limit_for(category) <= 0:
            problems.append(f"A positive {category.upper()} rate limit is required")
    if problems:
        raise RuntimeError(
            "Invalid production configuration: " + "; ".join(problems) + "."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
