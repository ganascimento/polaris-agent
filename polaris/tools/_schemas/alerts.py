from pydantic import BaseModel, ConfigDict, Field


class ListAlertsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EnableAlertInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_id: str = Field(min_length=1)


class DisableAlertInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_id: str = Field(min_length=1)


class UpdateAlertThresholdInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_id: str = Field(min_length=1)
    key: str = Field(min_length=1)
    value: int | float | str


class ListRecentTriggersInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_id: str | None = None
    limit: int = Field(default=10, ge=1, le=100)
