from __future__ import annotations

from datetime import date, time
from typing import Any

from pydantic import AliasChoices, BaseModel, Field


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
    template_id: int | None = None


class TemplateReorderIn(BaseModel):
    ids: list[int]
    version: int
    template_id: int | None = None


class TemplateCreateIn(BaseModel):
    name: str


class TemplateRenameIn(BaseModel):
    name: str
    version: int


class StaffInviteIn(BaseModel):
    invite_type: str = Field(
        default="employee", validation_alias=AliasChoices("invite_type", "type")
    )


class OneOffIn(BaseModel):
    date: date
    executor_id: int | None = None
    template_id: int | None = None
    start_time: time = time(9, 0)
    place: str = "Офис"


class MoveIn(BaseModel):
    date: date
    version: int


class VersionIn(BaseModel):
    version: int


class ExecutorSetIn(BaseModel):
    executor_id: int | None = None
    version: int


class RepeatCreateIn(BaseModel):
    executor_id: int | None = None
    template_id: int | None = None
    start_time: time = time(9, 0)
    place: str = "Офис"
    weekdays: list[int]
    count: int = Field(ge=1, le=100)


class ReminderSettingsIn(BaseModel):
    text: str
    time: str
    version: int
    template_id: int | None = None
    recipients_all: bool = True
    recipient_ids: list[int] = []


class ItemUpdateIn(BaseModel):
    checked: bool | None = None
    comment: str | None = None
    version: int


class CompleteIn(BaseModel):
    version: int
