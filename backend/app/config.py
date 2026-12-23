"""Runtime settings, read from environment variables (or a .env file)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(BACKEND_DIR / ".env", REPO_DIR / ".env"), extra="ignore")

    env: Literal["sample", "dev", "staging", "production"] = "sample"
    db_url: str = f"sqlite:///{(BACKEND_DIR / 'onboarding.db').as_posix()}"
    config_dir: Path = BACKEND_DIR / "config"
    upload_dir: Path = BACKEND_DIR / "uploads"
    # Sample env: create tables on startup. Production: run `alembic upgrade head` and set this false.
    auto_create_schema: bool = True

    # Mapping: heuristic (offline, deterministic), llm (Claude only), hybrid (both, merged)
    mapper_mode: Literal["heuristic", "llm", "hybrid"] = "hybrid"
    # Who answers in llm/hybrid mode: Claude (default) or a local model served by Ollama (free, offline).
    llm_provider: Literal["anthropic", "ollama"] = "anthropic"
    llm_model: str = "claude-opus-5-5"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b-instruct"
    ollama_num_ctx: int = 8192
    ollama_timeout: float = 1800.0
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    llm_refusal_fallback: bool = True
    review_confidence_threshold: float = 0.75

    # API security: when set, every /api request needs header X-API-Key
    api_key: str | None = None
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Alerts
    alert_webhook_url: str | None = None
    alert_exception_rate: float = 0.25

    # Mock billing API behaviour (failure injection to exercise retries)
    mock_api_fail_every: int = 0  # every Nth request fails with 500/429; 0 disables
    billing_api_base_url: str = "inprocess"
    billing_api_token: str | None = None
    http_retry_attempts: int = 5
    http_retry_max_wait: float = 2.0

    log_level: str = "INFO"
    log_json: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
