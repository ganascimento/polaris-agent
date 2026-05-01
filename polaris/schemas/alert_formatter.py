from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class AlertFormatterOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(..., min_length=1, max_length=2000)
