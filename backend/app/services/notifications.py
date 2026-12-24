from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Protocol

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import (
    DEFAULT_REMINDER_TEXT,
    KIND_EXECUTOR_ASSIGN_DATE,
    KIND_EXECUTOR_CANCEL,
    KIND_EXECUTOR_REISSUE,
    KIND_EXECUTOR_REPLACED,
    KIND_EXECUTOR_TASK_LINK,
    KIND_EXECUTOR_WEEKDAYS,
    KIND_STAFF_CANCEL,
    KIND_STAFF_MOVE,
    KIND_STAFF_REMINDER,
    EXECUTOR_LINK_PLACEHOLDER,
)
from app.core.logging import mask_tokens
from app.core.timeutils import day_month, now_utc, weekdays_phrase
from app.models import Cleaning, Executor, Notification, ReminderSettings, User


class MessageSender(Protocol):
    async def send(self, chat_id: int, text: str) -> int: ...


def _details_lines(
    *,
    start_time=None,
    place: str | None = None,
    executor_name: str | None = None,
    zones: list[dict] | None = None,
) -> list[str]:
    lines: list[str] = []
    if place:
        lines.append(f"Место: {place}")
    if start_time:
        lines.append(f"Время: {start_time}")
    if executor_name:
        lines.append(f"Исполнитель: {executor_name}")
    if zones is not None:
        lines.append("Что сделать:")
        for zone in zones:
            lines.append(f"{zone['name']}:")
            for item in zone.get("items", []):
                lines.append(f"• {item['name']}")
    return lines


def _task_lines(
    lead: str,
    *,
    url: str | None = None,
    start_time=None,
    place: str | None = None,
    executor_name: str | None = None,
    zones: list[dict] | None = None,
) -> str:
    lines = [lead, *_details_lines(
        start_time=start_time, place=place, executor_name=executor_name, zones=zones
    )]
    if url:
        lines.append(f"Чек-лист: {url}")
    return "\n".join(lines)


def executor_assign_text(
    day: date,
    *,
    start_time=None,
    place: str | None = None,
    executor_name: str | None = None,
    zones: list[dict] | None = None,
) -> str:
    return _task_lines(
        f"Уборка {day_month(day)}.",
        start_time=start_time,
        place=place,
        executor_name=executor_name,
        zones=zones,
    )


def executor_weekdays_text(
    days: list[int],
    *,
    start_time=None,
    place: str | None = None,
    executor_name: str | None = None,
    zones: list[dict] | None = None,
) -> str:
    phrase = weekdays_phrase(days)
    return _task_lines(
        f"Уборка офиса {phrase}.",
        start_time=start_time,
        place=place,
        executor_name=executor_name,
        zones=zones,
    )


def executor_task_text(
    day: date,
    url: str = EXECUTOR_LINK_PLACEHOLDER,
    *,
    start_time=None,
    place: str | None = None,
    executor_name: str | None = None,
    zones: list[dict] | None = None,
) -> str:
    return _task_lines(
        f"Уборка {day_month(day)}.",
        url=url,
        start_time=start_time,
        place=place,
        executor_name=executor_name,
        zones=zones,
    )


def executor_move_text(new_date: date) -> str:
    return f"Уборка перенесена на {day_month(new_date)}"


def executor_replaced_text(day: date) -> str:
    return f"Уборка {day_month(day)} передана другому исполнителю."


def executor_cancel_text(day: date) -> str:
    return f"Уборка {day_month(day)} отменена"


def staff_reminder_text(day: date, send_day: date, base_text: str) -> str:
    if day == send_day:
        lead = f"Сегодня, {day_month(day)}, уборка офиса."
    elif day == send_day + timedelta(days=1):
        lead = f"Завтра, {day_month(day)}, уборка офиса."
    else:
        lead = f"{day_month(day)}, уборка офиса."
    return f"{lead} {base_text}"


def staff_cancel_text(day: date) -> str:
    return f"Уборка {day_month(day)} отменена"


def staff_move_text(new_date: date) -> str:
    return f"Уборка перенесена на {day_month(new_date)}"


async def effective_reminder_text(db: AsyncSession) -> str:
    row = (
        await db.execute(select(ReminderSettings).order_by(ReminderSettings.id).limit(1))
    ).scalar_one_or_none()
    if row is not None and row.text:
        return row.text
    return DEFAULT_REMINDER_TEXT


async def enqueue(
    db: AsyncSession,
    *,
    clearing=None,  # noqa: ARG001 - зарезервировано для читаемости вызовов
    kind: str,
    text: str,
    recipient_type: str,
    chat_id: int | None,
    cleaning_id: int | None = None,
    user_id: int | None = None,
    executor_id: int | None = None,
    dedupe_key: str | None = None,
    now: datetime | None = None,
) -> Notification | None:
    """Положить уведомление в PostgreSQL-outbox (идемпотентно по dedupe_key)."""
    now = now or now_utc()
    if chat_id is None:
        return None
    if dedupe_key:
        existing = (
            await db.execute(select(Notification).where(Notification.dedupe_key == dedupe_key))
        ).scalar_one_or_none()
        if existing is not None:
            return existing
    notification = Notification(
        cleaning_id=cleaning_id,
        recipient_type=recipient_type,
        user_id=user_id,
        executor_id=executor_id,
        chat_id=chat_id,
        kind=kind,
        text=text,
        dedupe_key=dedupe_key,
        status="pending",
        attempts=0,
        max_attempts=settings.notification_max_attempts,
        next_attempt_at=now,
        created_at=now,
    )
    db.add(notification)
    await db.flush()
    return notification


async def active_staff_with_bot(db: AsyncSession) -> list[User]:
    rows = (
        await db.execute(
            select(User).where(User.is_enabled.is_(True), User.telegram_chat_id.is_not(None))
        )
    ).scalars()
    return list(rows)


async def staff_notifications_enqueue(
    db: AsyncSession,
    cleaning: Cleaning,
    *,
    kind: str,
    text: str,
    dedupe_prefix: str | None = None,
    now: datetime | None = None,
) -> int:
    """Разослать сотрудникам с подключённым ботом. Возвращает число получателей."""
    count = 0
    for user in await active_staff_with_bot(db):
        key = f"{dedupe_prefix}:{cleaning.id}:{user.id}" if dedupe_prefix else None
        await enqueue(
            db,
            kind=kind,
            text=text,
            recipient_type="user",
            chat_id=user.telegram_chat_id,
            cleaning_id=cleaning.id,
            user_id=user.id,
            dedupe_key=key,
            now=now,
        )
        count += 1
    return count


async def distinct_reminder_recipients(db: AsyncSession, cleaning_id: int) -> list[int]:
    rows = (
        await db.execute(
            select(Notification.user_id)
            .where(
                Notification.cleaning_id == cleaning_id,
                Notification.kind == KIND_STAFF_REMINDER,
                Notification.user_id.is_not(None),
                Notification.status == "sent",
            )
            .distinct()
        )
    ).scalars()
    return [r for r in rows if r is not None]


async def executor_enqueue(
    db: AsyncSession,
    executor: Executor,
    *,
    kind: str,
    text: str,
    cleaning_id: int | None = None,
    dedupe_key: str | None = None,
    now: datetime | None = None,
) -> Notification | None:
    return await enqueue(
        db,
        kind=kind,
        text=text,
        recipient_type="executor",
        chat_id=executor.telegram_chat_id,
        cleaning_id=cleaning_id,
        executor_id=executor.id,
        dedupe_key=dedupe_key,
        now=now,
    )


async def cancel_pending(
    db: AsyncSession,
    cleaning_id: int,
    *,
    kinds: list[str] | None = None,
    executor_id: int | None = None,
) -> None:
    stmt = update(Notification).where(
        Notification.cleaning_id == cleaning_id, Notification.status == "pending"
    )
    if kinds:
        stmt = stmt.where(Notification.kind.in_(kinds))
    if executor_id is not None:
        stmt = stmt.where(Notification.executor_id == executor_id)
    await db.execute(stmt.values(status="cancelled", last_error="Событие отменено"))


async def notification_stats(db: AsyncSession, cleanings: list[Cleaning]) -> dict[int, dict]:
    ids = [c.id for c in cleanings]
    result = {c.id: {"reminder_failed_count": 0, "executor_notification_failed": False} for c in cleanings}
    if not ids:
        return result
    rows = (
        await db.execute(
            select(
                Notification.cleaning_id,
                Notification.recipient_type,
                Notification.executor_id,
                Notification.user_id,
                Notification.kind,
            ).where(Notification.cleaning_id.in_(ids), Notification.status == "failed")
        )
    ).all()
    by_id = {c.id: c for c in cleanings}
    reminder_recipients: dict[int, set[int]] = {}
    for cleaning_id, recipient_type, executor_id, user_id, kind in rows:
        if kind == KIND_STAFF_REMINDER and recipient_type == "user" and user_id is not None:
            reminder_recipients.setdefault(cleaning_id, set()).add(user_id)
        if (
            recipient_type == "executor"
            and cleaning_id in by_id
            and executor_id == by_id[cleaning_id].executor_id
        ):
            result[cleaning_id]["executor_notification_failed"] = True
    for cid, users in reminder_recipients.items():
        result[cid]["reminder_failed_count"] = len(users)
    return result


async def dispatch_pending_notifications(
    db: AsyncSession,
    sender: MessageSender | None,
    *,
    now: datetime | None = None,
    limit: int = 100,
) -> int:
    """Доставить outbox. 3 попытки с интервалом в минуту; состояние — в PostgreSQL."""
    now = now or now_utc()
    rows = (
        await db.execute(
            select(Notification)
            .where(
                Notification.status == "pending",
                Notification.attempts < Notification.max_attempts,
                Notification.next_attempt_at <= now,
            )
            .order_by(Notification.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).scalars().all()
    sent = 0
    for notification in rows:
        # Перепроверяем получателя перед отправкой: отключённым и отозванным не пишем.
        if notification.recipient_type == "user":
            user = await db.get(User, notification.user_id) if notification.user_id else None
            if user is None or not user.is_enabled or user.telegram_chat_id is None:
                notification.status = "cancelled"
                notification.last_error = "Получатель отключён или бот не подключён"
                await db.commit()
                continue
            notification.chat_id = user.telegram_chat_id
        elif notification.recipient_type == "executor":
            executor = await db.get(Executor, notification.executor_id) if notification.executor_id else None
            if executor is None or executor.is_revoked or executor.telegram_chat_id is None:
                notification.status = "cancelled"
                notification.last_error = "Ссылка исполнителя отозвана"
                await db.commit()
                continue
            notification.chat_id = executor.telegram_chat_id

        send_text = notification.text
        if EXECUTOR_LINK_PLACEHOLDER in send_text:
            from app.services.access_links import resolve_executor_link_placeholder

            link_url = await resolve_executor_link_placeholder(
                db, notification.cleaning_id, notification.executor_id, now=now
            )
            if link_url is None:
                notification.status = "failed"
                notification.failed_at = now
                notification.last_error = "Ссылка исполнителя не найдена"
                await db.commit()
                continue
            send_text = send_text.replace(EXECUTOR_LINK_PLACEHOLDER, link_url)

        notification.attempts += 1
        notification.last_attempt_at = now
        try:
            if sender is None:
                raise RuntimeError("Telegram-бот не настроен")
            message_id = await sender.send(notification.chat_id, send_text)
            notification.status = "sent"
            notification.sent_at = now
            notification.telegram_message_id = message_id
            notification.last_error = None
            sent += 1
        except Exception as exc:  # noqa: BLE001 - любая ошибка Telegram сохраняется в outbox
            notification.last_error = mask_tokens(str(exc))[:1000]
            if notification.attempts >= notification.max_attempts:
                notification.status = "failed"
                notification.failed_at = now
            else:
                notification.next_attempt_at = now + timedelta(seconds=settings.notification_retry_seconds)
        await db.commit()
    return sent
