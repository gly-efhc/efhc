"""Strict administrative global daily statistics control."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, StrictBool


class DailyReportControlIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class DailyReportControlOut(BaseModel):
    enabled: bool
    start_period: datetime | None = None
