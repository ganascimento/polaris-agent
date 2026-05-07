from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
    )

    telegram_bot_token: str
    llm_api_key: str

    authorized_telegram_ids: Annotated[list[int], NoDecode] = []
    llm_provider: Literal["openai", "anthropic", "gemini"] = "anthropic"
    llm_monthly_budget_usd: Decimal = Decimal("5")
    stt_model_size: Literal["tiny", "base", "small", "medium"] = "small"
    stt_model_dir: Path | None = None
    data_dir: Path = Path("/data")
    timezone: str = "America/Sao_Paulo"
    locale: Literal["pt-BR", "en-US"] = "pt-BR"
    skip_auto_migrate: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    classifier_few_shot_k: int = Field(
        default=10,
        ge=0,
        le=50,
        description=(
            "Number of recent user corrections injected as few-shot examples "
            "in the transaction classifier prompt. Default 10; max 50."
        ),
    )
    audio_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    audio_max_duration_seconds: int = Field(default=300, ge=1)
    audio_max_size_bytes: int = Field(default=20 * 1024 * 1024, ge=1)
    alert_formatter_enabled: bool = True
    debate_global_deadline_s: float = Field(default=150.0, gt=0)
    debate_r1_timeout_s: float = Field(default=45.0, gt=0)
    debate_r2_per_agent_timeout_s: float = Field(default=25.0, gt=0)
    debate_r3_per_agent_timeout_s: float = Field(default=25.0, gt=0)
    debate_formatter_timeout_s: float = Field(default=10.0, gt=0)

    @field_validator("authorized_telegram_ids", mode="before")
    @classmethod
    def _parse_authorized_ids(cls, value):
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [int(part.strip()) for part in value.split(",") if part.strip()]
        return value

    @field_validator("llm_monthly_budget_usd")
    @classmethod
    def _budget_non_negative(cls, value: Decimal) -> Decimal:
        if value < 0:
            raise ValueError("llm_monthly_budget_usd must be >= 0")
        return value

    @model_validator(mode="after")
    def _default_stt_model_dir(self) -> "Settings":
        if self.stt_model_dir is None:
            self.stt_model_dir = self.data_dir / "whisper_models"
        return self

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir}/polaris.sqlite"
