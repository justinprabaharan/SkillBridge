from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    embedding_dimensions: Literal[256, 512, 1024] = 1024
    embedding_timeout_seconds: float = Field(default=30, gt=0, allow_inf_nan=False)
    embedding_live_execution_enabled: bool = False
    embedding_max_chunks_per_operation: int = Field(default=20, ge=1)
    anthropic_api_key: str | None = None
    anthropic_model_id: str | None = None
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
    data_dir: str = "data"
    database_url: SecretStr | None = None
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
