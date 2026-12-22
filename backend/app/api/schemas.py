from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field


class TelegramAuthIn(BaseModel):
    init_data: str | None = None
    widget: dict[str, Any] | None = None
    bot_secret: str | None = None
    invite_token: str | None = None


class BotLoginStatusIn(BaseModel):
    secret: str


class CompleteRegistrationIn(BaseModel):
    registration_token: str
    full_name: str


class ChangeNameIn(BaseModel):
    full_name: str
    version: int


class EnabledIn(BaseModel):
    enabled: bool
    version: int


class RoleToggleIn(BaseModel):
    enabled: bool
    version: int


class FirstHolderIn(BaseModel):
    user_id: int
    version: int


class TemplateNameIn(BaseModel):
    name: str
    version: int


class TemplateReorderIn(BaseModel):
    ids: list[int]
    version: int


class OneOffIn(BaseModel):
    date: date
    executor_id: int | None = None


class MoveIn(BaseModel):
    date: date
    version: int


class VersionIn(BaseModel):
    version: int


class ExecutorSetIn(BaseModel):
    executor_id: int | None = None
    version: int


class RepeatIn(BaseModel):
    weekdays: list[int]
    default_executor_id: int | None = None
    version: int


class ReminderSettingsIn(BaseModel):
    text: str
    time: str
    version: int


class ItemUpdateIn(BaseModel):
    checked: bool | None = None
    comment: str | None = None
    version: int


class CompleteIn(BaseModel):
    version: int
