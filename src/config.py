"""Application configuration loaded from environment variables or .env."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for Credit-Memo-Workbench."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: Literal["mock", "azure_openai", "openai", "anthropic", "gemini"] = "mock"
    azure_openai_endpoint: Optional[str] = None
    azure_openai_api_key: Optional[str] = None
    azure_openai_deployment: Optional[str] = None
    azure_openai_api_version: str = "2024-06-01"

    openai_api_key: Optional[str] = None
    openai_model: str = "gpt-4o-mini"

    anthropic_api_key: Optional[str] = None
    anthropic_model: str = "claude-3-5-sonnet-20241022"

    gemini_api_key: Optional[str] = None
    gemini_model: str = "gemini-flash-lite-latest"

    qdrant_url: Optional[str] = None
    audit_db_path: str = "credit_memo_workbench.db"
    otel_exporter: Literal["none", "console", "memory"] = "memory"
    otel_service_name: str = "credit-memo-workbench"
    app_version: str = "1.0.0"


def get_settings() -> Settings:
    """Return a fresh Settings instance reading current environment variables."""
    return Settings()
