from functools import lru_cache

from pydantic import Field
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
    bedrock_temperature: float | None = Field(default=0, ge=0, le=1, allow_inf_nan=False)
    anthropic_api_key: str | None = None
    anthropic_model_id: str | None = None
    max_upload_size_mb: int = Field(default=10, ge=1)
    max_pdf_pages: int = Field(default=100, ge=1)
    max_docx_expanded_size_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    max_docx_entry_size_bytes: int = Field(default=10 * 1024 * 1024, ge=1)
    max_docx_archive_entries: int = Field(default=1000, ge=1)
    max_extracted_text_chars: int = Field(default=1_000_000, ge=1)
    cors_origins: str = "http://localhost:5173"
    data_dir: str = "data"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
