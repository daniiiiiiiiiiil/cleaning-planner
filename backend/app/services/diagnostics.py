"""Диагностика окружения для /api/health/full.

Проверки не меняют данные и не читают события Google Calendar:
- Telegram API (getMe) с учётом прокси из настроек;
- наличие и валидность JSON сервисного аккаунта Google;
- доступность календаря через calendars.get (метаданные, не events.list);
- состояние outbox уведомлений в PostgreSQL.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logging import mask_tokens
from app.core.telegram_network import check_telegram_connectivity, resolve_telegram_proxy
from app.core.timeutils import now_utc
from app.models import Notification, ServiceHeartbeat

CALENDAR_HEALTH_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
NOTIFICATION_STATUSES = ("pending", "sent", "failed", "cancelled")


def _mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    return f"{local[:1]}***@{domain}"


def inspect_google_service_account() -> dict:
    """Проверить наличие и структуру JSON сервисного аккаунта (без сетевых запросов)."""
    path = settings.google_service_account_file.strip()
    calendar_configured = bool(settings.google_calendar_id.strip())
    result: dict = {
        "ok": False,
        "status": "not_configured",
        "calendar_configured": calendar_configured,
        "service_account_configured": bool(path),
        "file_exists": False,
        "json_valid": False,
        "detail": "Интеграция Google Calendar не настроена",
    }
    if not path and not calendar_configured:
        return result
    if not path:
        result.update(status="missing_path", detail="GOOGLE_SERVICE_ACCOUNT_FILE не задан")
        return result
    if not os.path.isfile(path):
        result.update(status="file_missing", detail="Файл сервисного аккаунта не найден")
        return result
    result["file_exists"] = True
    try:
        with open(path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    except (OSError, ValueError) as exc:
        result.update(status="invalid_json", detail=f"JSON сервисного аккаунта не читается: {type(exc).__name__}")
        return result
    result["json_valid"] = True
    if not isinstance(payload, dict) or payload.get("type") != "service_account":
        result.update(status="not_service_account", detail="JSON не является ключом сервисного аккаунта Google")
        return result
    if not payload.get("client_email") or not payload.get("private_key"):
        result.update(status="incomplete_json", detail="В JSON сервисного аккаунта нет client_email или private_key")
        return result
    result.update(
        ok=True,
        status="ok",
        detail="JSON сервисного аккаунта найден и корректен",
        client_email_masked=_mask_email(str(payload.get("client_email"))),
    )
    return result


def _probe_calendar_sync() -> dict:
    """Синхронный вызов calendars.get — только метаданные календаря, не события."""
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    credentials = service_account.Credentials.from_service_account_file(
        settings.google_service_account_file.strip(), scopes=[CALENDAR_HEALTH_SCOPE]
    )
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    calendar = service.calendars().get(calendarId=settings.google_calendar_id.strip()).execute(num_retries=0)
    return {"summary": calendar.get("summary")}


async def check_google_calendar_access(
    service_account_status: dict | None = None, *, timeout: float | None = None
) -> dict:
    """Проверить доступ к календарю без чтения событий (calendars.get)."""
    calendar_id = settings.google_calendar_id.strip()
    result: dict = {
        "ok": False,
        "status": "not_configured",
        "detail": "GOOGLE_CALENDAR_ID не задан",
        "read_mode": "calendars.get (метаданные; события не читаются)",
    }
    if not calendar_id:
        return result
    account = service_account_status or inspect_google_service_account()
    if not account.get("ok"):
        result.update(status="service_account_unavailable", detail="Сервисный аккаунт недоступен")
        return result
    started = time.perf_counter()
    try:
        await asyncio.wait_for(
            asyncio.to_thread(_probe_calendar_sync),
            timeout=timeout or settings.google_health_timeout_seconds,
        )
        result.update(
            ok=True,
            status="ok",
            detail="Календарь доступен сервисному аккаунту (метаданные получены)",
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except asyncio.TimeoutError:
        result.update(status="timeout", detail="Таймаут проверки доступности Google Calendar")
    except Exception as exc:  # noqa: BLE001
        status_code = getattr(getattr(exc, "resp", None), "status", None)
        if status_code == 404:
            result.update(
                status="not_found",
                detail="Календарь не найден или не открыт сервисному аккаунту",
            )
        elif status_code in (401, 403):
            result.update(status="access_denied", detail="Нет доступа к календарю (проверьте права сервисного аккаунта)")
        elif status_code:
            result.update(status="http_error", detail=f"Google Calendar ответил HTTP {status_code}")
        else:
            result.update(
                status="network_error",
                detail=f"Ошибка проверки Google Calendar: {mask_tokens(str(exc))[:250]}",
            )
    return result


async def get_outbox_status(db: AsyncSession, *, now: datetime | None = None) -> dict:
    """Состояние очереди уведомлений (outbox) из PostgreSQL."""
    now = now or now_utc()
    rows = (
        await db.execute(
            select(Notification.status, func.count(Notification.id)).group_by(Notification.status)
        )
    ).all()
    counts = {status: 0 for status in NOTIFICATION_STATUSES}
    for status, count in rows:
        counts[str(status)] = int(count)
    pending_due = int(
        (
            await db.execute(
                select(func.count(Notification.id)).where(
                    Notification.status == "pending", Notification.next_attempt_at <= now
                )
            )
        ).scalar_one()
    )
    oldest_pending = (
        await db.execute(
            select(func.min(Notification.created_at)).where(Notification.status == "pending")
        )
    ).scalar_one_or_none()
    return {
        "status_counts": counts,
        "pending_due_now": pending_due,
        "oldest_pending_at": oldest_pending.isoformat() if oldest_pending else None,
        "retry_interval_seconds": settings.notification_retry_seconds,
        "max_attempts": settings.notification_max_attempts,
    }


async def get_service_heartbeats(db: AsyncSession) -> list[dict]:
    rows = (await db.execute(select(ServiceHeartbeat))).scalars().all()
    return [
        {
            "name": row.name,
            "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
            "details": row.details,
        }
        for row in sorted(rows, key=lambda item: item.name)
    ]


async def collect_full_health(db: AsyncSession) -> dict:
    """Собрать полную диагностику. Никакие секреты/токены в ответ не попадают."""
    checked_at = now_utc()
    database_ok = False
    database_detail = "ok"
    try:
        await db.execute(text("SELECT 1"))
        database_ok = True
    except Exception as exc:  # noqa: BLE001
        database_detail = mask_tokens(str(exc))[:200]

    outbox = await get_outbox_status(db, now=checked_at) if database_ok else {
        "status_counts": {},
        "pending_due_now": 0,
        "oldest_pending_at": None,
    }
    heartbeats = await get_service_heartbeats(db) if database_ok else []
    try:
        if database_ok:
            await db.commit()
        else:
            await db.rollback()
    except Exception:  # noqa: BLE001 - недоступная БД не должна ломать сам диагностический ответ
        pass

    telegram = await check_telegram_connectivity(
        token=settings.telegram_bot_token,
        proxy_url=resolve_telegram_proxy(),
        timeout=settings.telegram_health_timeout_seconds,
    )
    service_account = inspect_google_service_account()
    calendar_configured = bool(settings.google_calendar_id.strip())
    calendar = (
        await check_google_calendar_access(service_account)
        if calendar_configured
        else {
            "ok": False,
            "status": "not_configured",
            "detail": "GOOGLE_CALENDAR_ID не задан",
            "read_mode": "calendars.get (метаданные; события не читаются)",
        }
    )

    degraded = False
    if not database_ok:
        degraded = True
    if telegram.status != "ok":
        degraded = True
    if calendar_configured and (not service_account.get("ok") or not calendar.get("ok")):
        degraded = True
    if outbox["status_counts"].get("failed", 0) > 0:
        degraded = True

    return {
        "status": "degraded" if degraded else "ok",
        "checked_at": checked_at.isoformat(),
        "database": {"ok": database_ok, "detail": database_detail},
        "telegram_api": telegram.as_dict(),
        "google_service_account": service_account,
        "google_calendar": calendar,
        "outbox": outbox,
        "services": heartbeats,
    }
