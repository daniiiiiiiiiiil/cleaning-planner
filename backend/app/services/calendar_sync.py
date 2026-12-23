from __future__ import annotations

import asyncio
import base64
import os
from datetime import date, datetime, time, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import STATUS_CANCELLED
from app.core.logging import mask_tokens
from app.core.timeutils import company_tz, now_utc
from app.models import Cleaning

CALENDAR_SUMMARY = "Уборка офиса"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"


class CalendarEventGone(Exception):
    """Событие удалено или изменено вручную в Google Calendar."""


class CalendarGateway(Protocol):
    async def create_event(self, cleaning: Cleaning) -> str: ...

    async def update_event(self, event_id: str, cleaning: Cleaning) -> None: ...

    async def delete_event(self, event_id: str) -> None: ...


def google_event_id(cleaning_id: int) -> str:
    """Детерминированный допустимый id события: повтор insert безопасен."""
    raw = base64.b32hexencode(f"office-cleaning-{cleaning_id}".encode("utf-8")).decode("ascii")
    return raw.rstrip("=").lower()


def event_body(day: date, start_time=None, place: str | None = None) -> dict:
    start_time = start_time or time(9, 0)
    start = datetime.combine(day, start_time, tzinfo=company_tz())
    end = start + timedelta(hours=1)
    body = {
        "summary": CALENDAR_SUMMARY,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
    }
    if place:
        body["location"] = place
    return body


class GoogleCalendarGateway:
    """Пишет в один общий Google Calendar. Никогда не читает список событий."""

    def __init__(self, calendar_id: str, service):
        self.calendar_id = calendar_id
        self.service = service

    def _insert(self, cleaning: Cleaning) -> str:
        from googleapiclient.errors import HttpError

        event_id = google_event_id(cleaning.id)
        body = event_body(cleaning.date, cleaning.start_time, cleaning.place)
        body["id"] = event_id
        try:
            self.service.events().insert(calendarId=self.calendar_id, body=body).execute()
            return event_id
        except HttpError as exc:
            if getattr(exc.resp, "status", None) == 409:
                # Предыдущая попытка insert дошла до Google, но ответ потерялся.
                return event_id
            raise

    def _update(self, event_id: str, cleaning: Cleaning) -> None:
        from googleapiclient.errors import HttpError

        try:
            self.service.events().update(
                calendarId=self.calendar_id,
                eventId=event_id,
                body=event_body(cleaning.date, cleaning.start_time, cleaning.place),
            ).execute()
        except HttpError as exc:
            if getattr(exc.resp, "status", None) in (404, 410):
                raise CalendarEventGone() from exc
            raise

    def _delete(self, event_id: str) -> None:
        from googleapiclient.errors import HttpError

        try:
            self.service.events().delete(calendarId=self.calendar_id, eventId=event_id).execute()
        except HttpError as exc:
            if getattr(exc.resp, "status", None) in (404, 410):
                raise CalendarEventGone() from exc
            raise

    async def create_event(self, cleaning: Cleaning) -> str:
        return await asyncio.to_thread(self._insert, cleaning)

    async def update_event(self, event_id: str, cleaning: Cleaning) -> None:
        await asyncio.to_thread(self._update, event_id, cleaning)

    async def delete_event(self, event_id: str) -> None:
        await asyncio.to_thread(self._delete, event_id)


def build_google_calendar_gateway() -> CalendarGateway | None:
    """None — интеграция не настроена. Реальные ошибки пробрасываются в ретраи."""
    if not settings.google_calendar_id.strip() or not settings.google_service_account_file.strip():
        return None
    path = settings.google_service_account_file
    if not os.path.isfile(path):
        raise RuntimeError("Файл сервисного аккаунта Google Calendar не найден")
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    credentials = service_account.Credentials.from_service_account_file(path, scopes=[CALENDAR_SCOPE])
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    return GoogleCalendarGateway(settings.google_calendar_id.strip(), service)


def _mark_failure(cleaning: Cleaning, exc: Exception | str, now: datetime) -> None:
    cleaning.calendar_state = "unsynced"
    cleaning.calendar_next_retry_at = now + timedelta(minutes=settings.calendar_retry_minutes)
    cleaning.calendar_last_error = mask_tokens(str(exc))[:500]


async def sync_pending_calendar(
    db: AsyncSession,
    gateway: CalendarGateway | None,
    *,
    now: datetime | None = None,
    limit: int = 100,
) -> int:
    """Синхронизировать отложенные операции. При ошибке — повтор через 10 минут.

    Система только пишет: insert/update/delete. Если событие удалили вручную,
    update/delete получает 404/410, событие не восстанавливается (calendar_lost).
    """
    now = now or now_utc()
    rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.calendar_state == "unsynced",
                Cleaning.calendar_next_retry_at.is_not(None),
                Cleaning.calendar_next_retry_at <= now,
            )
            .order_by(Cleaning.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    synced = 0
    for cleaning in rows:
        if gateway is None:
            _mark_failure(cleaning, "Google Calendar не настроен или недоступен", now)
            await db.commit()
            continue
        try:
            if cleaning.status == STATUS_CANCELLED:
                if cleaning.calendar_event_id:
                    try:
                        await gateway.delete_event(cleaning.calendar_event_id)
                    except CalendarEventGone:
                        pass
                    cleaning.calendar_event_id = None
                cleaning.calendar_state = "synced"
                cleaning.calendar_next_retry_at = None
                cleaning.calendar_last_error = None
                synced += 1
            elif cleaning.calendar_lost:
                # Событие когда-то удалили вручную — не восстанавливаем.
                cleaning.calendar_state = "synced"
                cleaning.calendar_next_retry_at = None
                cleaning.calendar_last_error = None
                synced += 1
            elif cleaning.calendar_event_id:
                try:
                    await gateway.update_event(cleaning.calendar_event_id, cleaning)
                except CalendarEventGone:
                    cleaning.calendar_event_id = None
                    cleaning.calendar_lost = True
                    cleaning.calendar_state = "synced"
                    cleaning.calendar_next_retry_at = None
                    cleaning.calendar_last_error = None
                    synced += 1
                else:
                    cleaning.calendar_state = "synced"
                    cleaning.calendar_next_retry_at = None
                    cleaning.calendar_last_error = None
                    synced += 1
            else:
                new_id = await gateway.create_event(cleaning)
                cleaning.calendar_event_id = new_id
                cleaning.calendar_state = "synced"
                cleaning.calendar_next_retry_at = None
                cleaning.calendar_last_error = None
                synced += 1
        except Exception as exc:  # noqa: BLE001
            _mark_failure(cleaning, exc, now)
        await db.commit()
    return synced
