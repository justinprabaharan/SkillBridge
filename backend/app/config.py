from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "SkillBridge AI"
    environment: str = "development"
    llm_provider: str = "mock"
    aws_region: str | None = None
    bedrock_model_id: str | None = None
    anthropic_api_key: str | None = None
    anthropic_model_id: str | None = None
    max_upload_size_mb: int = Field(default=10, ge=1)
    cors_origins: str = "http://localhost:5173"
    data_dir: str = "data"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
