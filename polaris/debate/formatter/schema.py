from __future__ import annotations

from pydantic import BaseModel, Field


class FormattedResponse(BaseModel):
    text: str = Field(min_length=1)
