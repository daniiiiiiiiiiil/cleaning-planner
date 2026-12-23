from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import (
    EXECUTOR_LINK_PLACEHOLDER,
    KIND_EXECUTOR_TASK_LINK,
    KIND_STAFF_REMINDER,
    STATUS_COMPLETED,
    STATUS_IN_PROGRESS,
    STATUS_NOT_DONE,
    STATUS_PLANNED,
)
from app.core.timeutils import local_midnight_utc, now_utc, to_local
from app.models import Cleaning, Executor, Notification, ReminderRecipient, ServiceHeartbeat, User
from app.services.access_links import issue_link
from app.services.calendar_sync import CalendarGateway, sync_pending_calendar
from app.services.cleanings import create_snapshot
from app.services.notifications import (
    DEFAULT_REMINDER_TEXT,
    MessageSender,
    active_staff_with_bot,
    dispatch_pending_notifications,
    enqueue,
    executor_task_text,
    staff_reminder_text,
)
from app.services.schedule import get_reminder_settings, topup_repeat
from app.services import template as template_service

logger = logging.getLogger("app.jobs")


async def finalize_overdue(db: AsyncSession, *, now: datetime | None = None) -> int:
    """В 00:00 следующего дня: «Идёт» → «Завершена», «Запланирована» → «Не проведена»."""
    now = now or now_utc()
    today = to_local(now).date()
    rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.date < today,
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .order_by(Cleaning.id)
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    changed = 0
    for cleaning in rows:
        if cleaning.status == STATUS_IN_PROGRESS:
            cleaning.status = STATUS_COMPLETED
            cleaning.completion_type = "auto"
            cleaning.completed_at = local_midnight_utc(cleaning.date + timedelta(days=1))
        else:
            cleaning.status = STATUS_NOT_DONE
            cleaning.completion_type = None
            cleaning.completed_at = None
        cleaning.version += 1
        cleaning.updated_at = now
        cleaning.reminder_due_at = None
        cleaning.executor_task_due_at = None
        await db.execute(
            update(Notification)
            .where(Notification.cleaning_id == cleaning.id, Notification.status == "pending")
            .values(status="cancelled", last_error="Уборка закрыта")
        )
        changed += 1
    if changed:
        await db.commit()
    return changed


async def create_due_checklists(db: AsyncSession, *, now: datetime | None = None) -> int:
    """В 00:00 дня уборки создаёт копию шаблона (если ещё не создана)."""
    now = now or now_utc()
    today = to_local(now).date()
    rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.date == today,
                Cleaning.checklist_created_at.is_(None),
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    created = 0
    for cleaning in rows:
        await create_snapshot(db, cleaning, now)
        created += 1
    if created:
        await db.commit()
    return created


async def send_due_staff_reminders(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Одно напоминание на уборку всем активным сотрудникам с подключённым ботом."""
    now = now or now_utc()
    today = to_local(now).date()
    rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.reminder_sent_at.is_(None),
                Cleaning.reminder_due_at.is_not(None),
                Cleaning.reminder_due_at <= now,
                Cleaning.date >= today,
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .order_by(Cleaning.id)
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    if not rows:
        return 0
    for cleaning in rows:
        reminder = await get_reminder_settings(db, cleaning.template_id)
        base_text = reminder.text or DEFAULT_REMINDER_TEXT
        text = staff_reminder_text(cleaning.date, today, base_text)
        if reminder.recipients_all:
            recipients = await active_staff_with_bot(db)
        else:
            selected_ids = (
                await db.execute(
                    select(ReminderRecipient.user_id).where(
                        ReminderRecipient.reminder_settings_id == reminder.id
                    )
                )
            ).scalars().all()
            recipients = (
                await db.execute(
                    select(User).where(
                        User.id.in_(list(selected_ids)),
                        User.is_enabled.is_(True),
                        User.telegram_chat_id.is_not(None),
                    )
                )
            ).scalars().all() if selected_ids else []
        for user in recipients:
            await enqueue(
                db,
                kind=KIND_STAFF_REMINDER,
                text=text,
                recipient_type="user",
                chat_id=user.telegram_chat_id,
                cleaning_id=cleaning.id,
                user_id=user.id,
                dedupe_key=f"staff_reminder:{cleaning.id}:{user.id}",
                now=now,
            )
        cleaning.reminder_sent_at = now
    await db.commit()
    return len(rows)


async def send_due_executor_tasks(db: AsyncSession, *, now: datetime | None = None) -> int:
    """За день до уборки во время напоминания — сообщение о задании с персональной ссылкой."""
    now = now or now_utc()
    today = to_local(now).date()
    rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.executor_id.is_not(None),
                Cleaning.executor_task_sent_at.is_(None),
                Cleaning.executor_task_due_at.is_not(None),
                Cleaning.executor_task_due_at <= now,
                Cleaning.date >= today,
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .order_by(Cleaning.id)
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    sent = 0
    for cleaning in rows:
        executor = await db.get(Executor, cleaning.executor_id)
        if executor is None or executor.is_revoked or executor.telegram_chat_id is None:
            cleaning.executor_task_due_at = None
            continue
        await issue_link(db, cleaning.id, executor.id, now=now)
        template = await template_service.get_template(db, cleaning.template_id)
        await enqueue(
            db,
            kind=KIND_EXECUTOR_TASK_LINK,
            text=executor_task_text(
                cleaning.date,
                EXECUTOR_LINK_PLACEHOLDER,
                start_time=cleaning.start_time.strftime("%H:%M"),
                place=cleaning.place,
                executor_name=executor.name,
                zones=template["zones"],
            ),
            recipient_type="executor",
            chat_id=executor.telegram_chat_id,
            cleaning_id=cleaning.id,
            executor_id=executor.id,
            now=now,
        )
        cleaning.executor_task_sent_at = now
        cleaning.executor_informed_at = cleaning.executor_informed_at or now
        sent += 1
    if rows:
        await db.commit()
    return sent


async def touch_heartbeat(
    db: AsyncSession, name: str, *, now: datetime | None = None, details: dict | None = None
) -> None:
    now = now or now_utc()
    row = await db.get(ServiceHeartbeat, name)
    if row is None:
        db.add(ServiceHeartbeat(name=name, last_seen_at=now, details=details))
    else:
        row.last_seen_at = now
        row.details = details
    await db.commit()


async def run_tick(
    *,
    now: datetime | None = None,
    sender: MessageSender | None = None,
    gateway: CalendarGateway | None = None,
    session_factory=None,
) -> dict:
    """Один идемпотентный проход фоновых задач. Переживает перезапуск: состояние в БД."""
    from app.db import SessionLocal

    now = now or now_utc()
    factory = session_factory or SessionLocal
    result: dict[str, int] = {}
    async with factory() as db:
        try:
            result["finalized"] = await finalize_overdue(db, now=now)
            result["checklists_created"] = await create_due_checklists(db, now=now)
            result["repeat_created"] = await topup_repeat(db, now=now)
            result["reminders_dispatched"] = await send_due_staff_reminders(db, now=now)
            result["executor_tasks_dispatched"] = await send_due_executor_tasks(db, now=now)
            result["sent"] = await dispatch_pending_notifications(db, sender, now=now)
            result["calendar_synced"] = await sync_pending_calendar(db, gateway, now=now)
            await db.commit()
        except Exception:
            await db.rollback()
            logger.exception("Ошибка фонового прохода")
            raise
    return result
