from pydantic import BaseModel, ConfigDict, Field


class Transcription(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    language: str
    confidence: float = Field(ge=0.0, le=1.0)
    duration_seconds: float = Field(ge=0.0)
