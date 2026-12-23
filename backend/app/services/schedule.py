from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import (
    DEFAULT_REMINDER_TEXT,
    EXECUTOR_LINK_PLACEHOLDER,
    KIND_EXECUTOR_ASSIGN_DATE,
    KIND_EXECUTOR_CANCEL,
    KIND_EXECUTOR_MOVE,
    KIND_EXECUTOR_REPLACED,
    KIND_EXECUTOR_TASK_LINK,
    KIND_EXECUTOR_WEEKDAYS,
    KIND_STAFF_CANCEL,
    KIND_STAFF_MOVE,
    KIND_STAFF_REMINDER,
    MSG_CONFLICT,
    MSG_DUPLICATE_CLEANING,
    MSG_EMPTY_TEMPLATE,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_IN_PROGRESS,
    STATUS_PLANNED,
)
from app.core.errors import ApiError
from app.core.timeutils import company_tz, day_month, local_today, now_utc, to_local
from app.core.validation import clean_text, format_hhmm, parse_hhmm, require_length
from app.models import (
    Cleaning,
    CleaningItem,
    CleaningRepeat,
    CleaningTemplate,
    Executor,
    Notification,
    ReminderRecipient,
    ReminderSettings,
    TemplateItem,
    TemplateZone,
    User,
)
from app.services.access_links import issue_link, revoke_links_for_cleaning
from app.services.cleanings import (
    create_snapshot,
    get_cleaning,
    serialize_summaries,
    serialize_summary,
)
from app.services.notifications import (
    cancel_pending,
    distinct_reminder_recipients,
    enqueue,
    executor_assign_text,
    executor_cancel_text,
    executor_move_text,
    executor_replaced_text,
    executor_task_text,
    executor_weekdays_text,
    notification_stats,
    staff_cancel_text,
    staff_move_text,
)
from app.services import template as template_service


def _now(now: datetime | None) -> datetime:
    return now or now_utc()


def _local_today(now: datetime) -> date:
    return to_local(now).date()


def _format_time(value: time) -> str:
    return value.strftime("%H:%M")


def _coerce_start_time(value: time | str | None) -> time:
    if value is None:
        return time(9, 0)
    if isinstance(value, time):
        return value.replace(tzinfo=None, second=0, microsecond=0)
    try:
        minutes = parse_hhmm(str(value))
    except ApiError as exc:
        raise ApiError(422, "Время начала: формат ЧЧ:ММ") from exc
    return time(minutes // 60, minutes % 60)


def _clean_place(value: str | None) -> str:
    return require_length(value or "", "Место", 1, 200)


async def _validate_active_executor(db: AsyncSession, executor_id: int | None) -> Executor | None:
    if executor_id is None:
        return None
    executor = await db.get(Executor, executor_id)
    if executor is None or executor.is_revoked:
        raise ApiError(422, "Исполнитель: выберите зарегистрированного активного исполнителя")
    return executor


async def _slot_occupied(
    db: AsyncSession,
    *,
    day: date,
    start_time: time,
    place: str,
    executor_id: int | None,
    exclude_id: int | None = None,
) -> bool:
    stmt = select(func.count()).select_from(Cleaning).where(
        Cleaning.date == day,
        Cleaning.start_time == start_time,
        Cleaning.place == place,
        Cleaning.status != STATUS_CANCELLED,
    )
    if executor_id is None:
        stmt = stmt.where(Cleaning.executor_id.is_(None))
    else:
        stmt = stmt.where(Cleaning.executor_id == executor_id)
    if exclude_id is not None:
        stmt = stmt.where(Cleaning.id != exclude_id)
    return int((await db.execute(stmt)).scalar_one()) > 0


async def _assert_slot_free(
    db: AsyncSession,
    *,
    day: date,
    start_time: time,
    place: str,
    executor_id: int | None,
    exclude_id: int | None = None,
) -> None:
    if await _slot_occupied(
        db,
        day=day,
        start_time=start_time,
        place=place,
        executor_id=executor_id,
        exclude_id=exclude_id,
    ):
        raise ApiError(409, MSG_DUPLICATE_CLEANING)


async def get_reminder_settings(
    db: AsyncSession, template_id: int | None = None, *, lock: bool = False
) -> ReminderSettings:
    if template_id is None:
        template = await template_service.ensure_default_template(db)
        template_id = template.id
    else:
        template = await db.get(CleaningTemplate, template_id)
        if template is None:
            raise ApiError(404, "Шаблон не найден.")
    stmt = select(ReminderSettings).where(ReminderSettings.template_id == template.id)
    if lock:
        stmt = stmt.with_for_update()
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        row = ReminderSettings(
            template_id=template.id,
            text=None,
            time_minute=16 * 60,
            recipients_all=True,
            version=1,
        )
        db.add(row)
        await db.flush()
    return row


async def serialize_reminder_settings(db: AsyncSession, row: ReminderSettings) -> dict:
    selected = (
        await db.execute(
            select(ReminderRecipient.user_id)
            .where(ReminderRecipient.reminder_settings_id == row.id)
            .order_by(ReminderRecipient.user_id)
        )
    ).scalars().all()
    return {
        "id": row.id,
        "template_id": row.template_id,
        "text": row.text or DEFAULT_REMINDER_TEXT,
        "custom_text": row.text,
        "default_text": DEFAULT_REMINDER_TEXT,
        "time": format_hhmm(row.time_minute),
        "recipients_all": row.recipients_all,
        "recipient_ids": [] if row.recipients_all else list(selected),
        "version": row.version,
    }


def compute_reminder_due(day: date, time_minute: int, now: datetime) -> datetime | None:
    """Когда напоминание/задание должно уйти. Если момент прошёл — немедленно."""
    now = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    today = to_local(now).date()
    if day < today:
        return None
    if day == today:
        return now
    hour, minute = divmod(time_minute, 60)
    local_due = datetime.combine(day - timedelta(days=1), time(hour, minute), tzinfo=company_tz())
    due = local_due.astimezone(timezone.utc)
    if due <= now:
        return now
    return due


async def update_reminder_settings(
    db: AsyncSession,
    *,
    text: str,
    time_value: str,
    expected_version: int,
    template_id: int | None = None,
    recipients_all: bool = True,
    recipient_ids: list[int] | None = None,
    now: datetime | None = None,
) -> dict:
    now = _now(now)
    row = await get_reminder_settings(db, template_id, lock=True)
    if row.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    cleaned = require_length(text, "Текст напоминания", 10, 500)
    minutes = parse_hhmm(time_value)
    selected_ids = sorted({int(uid) for uid in (recipient_ids or [])})
    if not recipients_all:
        if not selected_ids:
            raise ApiError(422, "Получатели: выберите хотя бы одного сотрудника")
        found = (
            await db.execute(select(func.count()).select_from(User).where(User.id.in_(selected_ids)))
        ).scalar_one()
        if int(found) != len(selected_ids):
            raise ApiError(422, "Получатели: выберите сотрудников из списка")
    row.text = cleaned
    row.time_minute = minutes
    row.recipients_all = bool(recipients_all)
    row.version += 1
    row.updated_at = now
    await db.execute(
        delete(ReminderRecipient).where(ReminderRecipient.reminder_settings_id == row.id)
    )
    if not recipients_all:
        for user_id in selected_ids:
            db.add(ReminderRecipient(reminder_settings_id=row.id, user_id=user_id))
    await db.flush()
    today = _local_today(now)
    unsent = (
        await db.execute(
            select(Cleaning).where(
                Cleaning.template_id == row.template_id,
                Cleaning.date >= today,
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
                Cleaning.reminder_sent_at.is_(None),
            )
        )
    ).scalars().all()
    for cleaning in unsent:
        cleaning.reminder_due_at = compute_reminder_due(cleaning.date, minutes, now)
    unsent_tasks = (
        await db.execute(
            select(Cleaning).where(
                Cleaning.template_id == row.template_id,
                Cleaning.date >= today,
                Cleaning.executor_id.is_not(None),
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
                Cleaning.executor_task_sent_at.is_(None),
            )
        )
    ).scalars().all()
    for cleaning in unsent_tasks:
        cleaning.executor_task_due_at = compute_reminder_due(cleaning.date, minutes, now)
    await db.commit()
    return await serialize_reminder_settings(db, row)


def _task_kwargs(template: dict, cleaning: Cleaning, executor_name: str | None) -> dict:
    return {
        "start_time": _format_time(cleaning.start_time),
        "place": cleaning.place,
        "executor_name": executor_name,
        "zones": template["zones"],
    }


def _new_cleaning(
    *,
    day: date,
    executor_id: int | None,
    template_id: int,
    start_time: time,
    place: str,
    origin: str,
    repeat_managed: bool,
    repeat_id: int | None,
    created_by_user_id: int | None,
    now: datetime,
    reminder_due_at: datetime | None,
    executor_task_due_at: datetime | None,
) -> Cleaning:
    return Cleaning(
        date=day,
        template_id=template_id,
        start_time=start_time,
        place=place,
        status=STATUS_PLANNED,
        executor_id=executor_id,
        executor_overridden=False,
        origin=origin,
        repeat_managed=repeat_managed,
        repeat_id=repeat_id,
        hidden_from_schedule=False,
        created_by_user_id=created_by_user_id,
        version=1,
        created_at=now,
        updated_at=now,
        reminder_due_at=reminder_due_at,
        executor_task_due_at=executor_task_due_at,
        calendar_state="unsynced",
        calendar_next_retry_at=now,
        calendar_lost=False,
    )


async def create_one_off(
    db: AsyncSession,
    *,
    day: date,
    executor_id: int | None,
    actor_id: int | None,
    template_id: int | None = None,
    start_time: time | str | None = None,
    place: str | None = None,
    now: datetime | None = None,
) -> dict:
    now = _now(now)
    today = _local_today(now)
    if day < today or day > today + timedelta(days=366):
        raise ApiError(422, "Дата уборки: не раньше сегодняшней и не позже чем через 366 дней")
    template = await template_service.get_template(db, template_id)
    if template["total_items"] == 0:
        raise ApiError(409, MSG_EMPTY_TEMPLATE)
    executor = await _validate_active_executor(db, executor_id)
    start_t = _coerce_start_time(start_time)
    clean_place = _clean_place(place)
    await _assert_slot_free(
        db,
        day=day,
        start_time=start_t,
        place=clean_place,
        executor_id=executor.id if executor else None,
    )
    reminder = await get_reminder_settings(db, template["id"])
    due = compute_reminder_due(day, reminder.time_minute, now)
    cleaning = _new_cleaning(
        day=day,
        executor_id=executor.id if executor else None,
        template_id=template["id"],
        start_time=start_t,
        place=clean_place,
        origin="one_off",
        repeat_managed=False,
        repeat_id=None,
        created_by_user_id=actor_id,
        now=now,
        reminder_due_at=due,
        executor_task_due_at=due if executor is not None else None,
    )
    if executor is not None:
        cleaning.executor_informed_at = now
    db.add(cleaning)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ApiError(409, MSG_DUPLICATE_CLEANING) from exc
    if day == today:
        await create_snapshot(db, cleaning, now)
    if executor is not None:
        await enqueue(
            db,
            kind=KIND_EXECUTOR_ASSIGN_DATE,
            text=executor_assign_text(day, **_task_kwargs(template, cleaning, executor.name)),
            recipient_type="executor",
            chat_id=executor.telegram_chat_id,
            cleaning_id=cleaning.id,
            executor_id=executor.id,
            now=now,
        )
    await db.commit()
    return await serialize_summary(db, cleaning)


async def _staff_recipients_with_bot(db: AsyncSession, user_ids: list[int]) -> list[User]:
    if not user_ids:
        return []
    rows = (
        await db.execute(
            select(User).where(
                User.id.in_(user_ids),
                User.is_enabled.is_(True),
                User.telegram_chat_id.is_not(None),
            )
        )
    ).scalars().all()
    return list(rows)


async def _notify_reminder_recipients(
    db: AsyncSession,
    cleaning: Cleaning,
    *,
    kind: str,
    text: str,
    dedupe_prefix: str | None,
    now: datetime,
) -> int:
    recipients = await distinct_reminder_recipients(db, cleaning.id)
    users = await _staff_recipients_with_bot(db, recipients)
    count = 0
    for user in users:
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


async def _cancel_cleaning_core(
    db: AsyncSession, cleaning: Cleaning, *, now: datetime, hidden_from_schedule: bool
) -> None:
    day = cleaning.date
    if cleaning.reminder_sent_at is not None:
        await _notify_reminder_recipients(
            db,
            cleaning,
            kind=KIND_STAFF_CANCEL,
            text=staff_cancel_text(day),
            dedupe_prefix="staff_cancel",
            now=now,
        )
    await cancel_pending(
        db,
        cleaning.id,
        kinds=[KIND_STAFF_REMINDER, KIND_STAFF_MOVE, KIND_EXECUTOR_TASK_LINK, KIND_EXECUTOR_MOVE],
    )
    if cleaning.executor_id is not None and cleaning.executor_informed_at is not None:
        executor = await db.get(Executor, cleaning.executor_id)
        if executor is not None and executor.telegram_chat_id is not None:
            await enqueue(
                db,
                kind=KIND_EXECUTOR_CANCEL,
                text=executor_cancel_text(day),
                recipient_type="executor",
                chat_id=executor.telegram_chat_id,
                cleaning_id=cleaning.id,
                executor_id=executor.id,
                now=now,
            )
    cleaning.status = STATUS_CANCELLED
    cleaning.cancelled_at = now
    cleaning.hidden_from_schedule = cleaning.hidden_from_schedule or hidden_from_schedule
    cleaning.reminder_due_at = None
    cleaning.executor_task_due_at = None
    cleaning.version += 1
    cleaning.updated_at = now
    if cleaning.calendar_lost:
        cleaning.calendar_state = "synced"
        cleaning.calendar_next_retry_at = None
    else:
        cleaning.calendar_state = "unsynced"
        cleaning.calendar_next_retry_at = now


async def cancel_cleaning(
    db: AsyncSession, cleaning_id: int, expected_version: int, *, now: datetime | None = None
) -> dict:
    now = _now(now)
    cleaning = await get_cleaning(db, cleaning_id, lock=True)
    if cleaning.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    if cleaning.status != STATUS_PLANNED:
        raise ApiError(409, "Отменить можно только запланированную уборку.")
    if cleaning.date == _local_today(now):
        marked = (
            await db.execute(
                select(func.count())
                .select_from(CleaningItem)
                .where(
                    CleaningItem.cleaning_id == cleaning.id,
                    (CleaningItem.is_checked.is_(True)) | (CleaningItem.comment.is_not(None)),
                )
            )
        ).scalar_one()
        if int(marked) > 0:
            raise ApiError(409, "В уборке уже есть отметки — отменить нельзя.")
    await _cancel_cleaning_core(db, cleaning, now=now, hidden_from_schedule=False)
    await db.commit()
    return await serialize_summary(db, cleaning)


async def move_cleaning(
    db: AsyncSession,
    cleaning_id: int,
    new_date: date,
    expected_version: int,
    *,
    now: datetime | None = None,
) -> dict:
    now = _now(now)
    today = _local_today(now)
    cleaning = await get_cleaning(db, cleaning_id, lock=True)
    if cleaning.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    if cleaning.status != STATUS_PLANNED:
        raise ApiError(409, "Перенести можно только запланированную уборку.")
    if cleaning.date == today:
        raise ApiError(409, "Сегодняшнюю уборку перенести нельзя.")
    if new_date < today or new_date > today + timedelta(days=366):
        raise ApiError(422, "Дата уборки: не раньше сегодняшней и не позже чем через 366 дней")
    if new_date == cleaning.date:
        return await serialize_summary(db, cleaning)
    if new_date == today and not await template_service.has_any_item(db, cleaning.template_id):
        raise ApiError(409, MSG_EMPTY_TEMPLATE)
    await _assert_slot_free(
        db,
        day=new_date,
        start_time=cleaning.start_time,
        place=cleaning.place,
        executor_id=cleaning.executor_id,
        exclude_id=cleaning.id,
    )
    old_date = cleaning.date
    if cleaning.repeat_managed:
        cleaning.repeat_managed = False
        cleaning.repeat_id = None
    reminder_sent = cleaning.reminder_sent_at is not None
    was_informed = cleaning.executor_id is not None and cleaning.executor_informed_at is not None
    old_executor = await db.get(Executor, cleaning.executor_id) if cleaning.executor_id else None
    await revoke_links_for_cleaning(db, cleaning.id, now=now)
    await cancel_pending(
        db, cleaning.id, kinds=[KIND_STAFF_MOVE, KIND_EXECUTOR_MOVE, KIND_EXECUTOR_TASK_LINK]
    )
    if reminder_sent:
        await _notify_reminder_recipients(
            db,
            cleaning,
            kind=KIND_STAFF_MOVE,
            text=staff_move_text(new_date),
            dedupe_prefix=None,
            now=now,
        )
    if was_informed and old_executor is not None:
        await enqueue(
            db,
            kind=KIND_EXECUTOR_MOVE,
            text=executor_move_text(new_date),
            recipient_type="executor",
            chat_id=old_executor.telegram_chat_id,
            cleaning_id=cleaning.id,
            executor_id=old_executor.id,
            now=now,
        )
    reminder = await get_reminder_settings(db, cleaning.template_id)
    cleaning.date = new_date
    cleaning.updated_at = now
    cleaning.version += 1
    if old_date == today:
        from sqlalchemy import delete as sa_delete, update as sa_update

        await db.execute(
            sa_update(CleaningItem).where(CleaningItem.cleaning_id == cleaning.id).values(is_checked=False)
        )
        await db.execute(sa_delete(CleaningItem).where(CleaningItem.cleaning_id == cleaning.id))
        cleaning.checklist_created_at = None
    if new_date == today:
        await create_snapshot(db, cleaning, now)
    if not reminder_sent:
        cleaning.reminder_due_at = compute_reminder_due(new_date, reminder.time_minute, now)
    if cleaning.executor_id is not None:
        cleaning.executor_task_due_at = compute_reminder_due(new_date, reminder.time_minute, now)
        cleaning.executor_task_sent_at = None
        if was_informed:
            cleaning.executor_informed_at = cleaning.executor_informed_at or now
    else:
        cleaning.executor_task_due_at = None
        cleaning.executor_task_sent_at = None
    if not cleaning.calendar_lost:
        cleaning.calendar_state = "unsynced"
        cleaning.calendar_next_retry_at = now
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ApiError(409, MSG_DUPLICATE_CLEANING) from exc
    return await serialize_summary(db, cleaning)


async def set_cleaning_executor(
    db: AsyncSession,
    cleaning_id: int,
    executor_id: int | None,
    expected_version: int,
    *,
    now: datetime | None = None,
) -> dict:
    now = _now(now)
    cleaning = await get_cleaning(db, cleaning_id, lock=True)
    if cleaning.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    if cleaning.status != STATUS_PLANNED:
        raise ApiError(409, "Менять исполнителя можно, только пока уборка в статусе «Запланирована».")
    new_executor = await _validate_active_executor(db, executor_id)
    old_executor_id = cleaning.executor_id
    if old_executor_id == executor_id:
        return await serialize_summary(db, cleaning)
    await _assert_slot_free(
        db,
        day=cleaning.date,
        start_time=cleaning.start_time,
        place=cleaning.place,
        executor_id=executor_id,
        exclude_id=cleaning.id,
    )
    old_executor = await db.get(Executor, old_executor_id) if old_executor_id else None
    was_informed = old_executor is not None and cleaning.executor_informed_at is not None
    if old_executor is not None:
        await revoke_links_for_cleaning(db, cleaning.id, now=now)
        await cancel_pending(db, cleaning.id, kinds=[KIND_EXECUTOR_TASK_LINK])
        if was_informed and old_executor.telegram_chat_id is not None:
            await enqueue(
                db,
                kind=KIND_EXECUTOR_REPLACED,
                text=executor_replaced_text(cleaning.date),
                recipient_type="executor",
                chat_id=old_executor.telegram_chat_id,
                cleaning_id=cleaning.id,
                executor_id=old_executor.id,
                now=now,
            )
    cleaning.executor_id = executor_id
    cleaning.executor_overridden = True
    cleaning.executor_informed_at = None
    cleaning.executor_task_sent_at = None
    cleaning.executor_task_due_at = None
    cleaning.version += 1
    cleaning.updated_at = now
    template = await template_service.get_template(db, cleaning.template_id)
    if new_executor is not None:
        reminder = await get_reminder_settings(db, cleaning.template_id)
        cleaning.executor_task_due_at = compute_reminder_due(
            cleaning.date, reminder.time_minute, now
        )
        cleaning.executor_informed_at = now
        await enqueue(
            db,
            kind=KIND_EXECUTOR_ASSIGN_DATE,
            text=executor_assign_text(
                cleaning.date, **_task_kwargs(template, cleaning, new_executor.name)
            ),
            recipient_type="executor",
            chat_id=new_executor.telegram_chat_id,
            cleaning_id=cleaning.id,
            executor_id=new_executor.id,
            now=now,
        )
    await db.commit()
    return await serialize_summary(db, cleaning)


def _validate_weekdays(weekdays: list[int]) -> list[int]:
    try:
        clean_days = sorted({int(d) for d in weekdays})
    except (TypeError, ValueError) as exc:
        raise ApiError(422, "Дни недели: выберите дни с понедельника по воскресенье") from exc
    if not clean_days:
        raise ApiError(422, "Дни недели: выберите хотя бы один день")
    if any(d < 0 or d > 6 for d in clean_days):
        raise ApiError(422, "Дни недели: выберите дни с понедельника по воскресенье")
    return clean_days


def serialize_executor_brief(executor: Executor | None) -> dict | None:
    if executor is None:
        return None
    return {"id": executor.id, "name": executor.name, "is_revoked": executor.is_revoked}


async def serialize_repeat(db: AsyncSession, row: CleaningRepeat) -> dict:
    executor = await db.get(Executor, row.executor_id) if row.executor_id else None
    template = await db.get(CleaningTemplate, row.template_id)
    return {
        "id": row.id,
        "executor": serialize_executor_brief(executor),
        "template_id": row.template_id,
        "template_name": template.name if template else None,
        "start_time": _format_time(row.start_time),
        "place": row.place,
        "weekdays": sorted(row.weekdays or []),
        "total_count": row.total_count,
        "created_count": row.created_count,
        "is_active": row.is_active,
        "version": row.version,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def list_repeats(db: AsyncSession) -> list[dict]:
    rows = (
        await db.execute(select(CleaningRepeat).order_by(CleaningRepeat.id.desc()))
    ).scalars().all()
    return [await serialize_repeat(db, row) for row in rows]


async def create_repeat(
    db: AsyncSession,
    *,
    executor_id: int | None,
    template_id: int | None,
    weekdays: list[int],
    count: int,
    start_time: time | str | None = None,
    place: str | None = None,
    actor_id: int | None = None,
    now: datetime | None = None,
) -> dict:
    now = _now(now)
    clean_days = _validate_weekdays(weekdays)
    try:
        total_count = int(count)
    except (TypeError, ValueError) as exc:
        raise ApiError(422, "Количество повторов: от 1 до 100") from exc
    if total_count < 1 or total_count > 100:
        raise ApiError(422, "Количество повторов: от 1 до 100")
    template = await template_service.get_template(db, template_id)
    if template["total_items"] == 0:
        raise ApiError(409, MSG_EMPTY_TEMPLATE)
    executor = await _validate_active_executor(db, executor_id)
    start_t = _coerce_start_time(start_time)
    clean_place = _clean_place(place)
    reminder = await get_reminder_settings(db, template["id"])
    days: list[date] = []
    cursor = _local_today(now) + timedelta(days=1)
    max_cursor = cursor + timedelta(days=366 * 5)
    while len(days) < total_count and cursor <= max_cursor:
        if cursor.weekday() in clean_days and not await _slot_occupied(
            db,
            day=cursor,
            start_time=start_t,
            place=clean_place,
            executor_id=executor.id if executor else None,
        ):
            days.append(cursor)
        cursor += timedelta(days=1)
    if len(days) < total_count:
        raise ApiError(409, "Не удалось найти достаточно свободных дат для повтора.")
    repeat = CleaningRepeat(
        executor_id=executor.id if executor else None,
        template_id=template["id"],
        start_time=start_t,
        place=clean_place,
        weekdays=clean_days,
        total_count=total_count,
        created_count=0,
        is_active=True,
        created_by_user_id=actor_id,
        created_at=now,
        updated_at=now,
        version=1,
    )
    db.add(repeat)
    await db.flush()
    cleanings: list[Cleaning] = []
    for day in days:
        cleaning = _new_cleaning(
            day=day,
            executor_id=executor.id if executor else None,
            template_id=template["id"],
            start_time=start_t,
            place=clean_place,
            origin="repeat",
            repeat_managed=True,
            repeat_id=repeat.id,
            created_by_user_id=actor_id,
            now=now,
            reminder_due_at=compute_reminder_due(day, reminder.time_minute, now),
            executor_task_due_at=(
                compute_reminder_due(day, reminder.time_minute, now) if executor is not None else None
            ),
        )
        if executor is not None:
            cleaning.executor_informed_at = now
        db.add(cleaning)
        cleanings.append(cleaning)
    repeat.created_count = len(cleanings)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise ApiError(409, MSG_DUPLICATE_CLEANING) from exc
    if executor is not None:
        await enqueue(
            db,
            kind=KIND_EXECUTOR_WEEKDAYS,
            text=executor_weekdays_text(
                clean_days,
                start_time=_format_time(start_t),
                place=clean_place,
                executor_name=executor.name,
                zones=template["zones"],
            ),
            recipient_type="executor",
            chat_id=executor.telegram_chat_id,
            executor_id=executor.id,
            now=now,
        )
    await db.commit()
    summaries = await serialize_summaries(db, cleanings)
    return {
        "repeat": await serialize_repeat(db, repeat),
        "cleanings": summaries,
        "created": len(summaries),
    }


async def stop_repeat(
    db: AsyncSession,
    repeat_id: int,
    expected_version: int,
    *,
    now: datetime | None = None,
) -> dict:
    now = _now(now)
    repeat = (
        await db.execute(
            select(CleaningRepeat).where(CleaningRepeat.id == repeat_id).with_for_update()
        )
    ).scalar_one_or_none()
    if repeat is None:
        raise ApiError(404, "Повтор не найден.")
    if repeat.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    if repeat.is_active:
        repeat.is_active = False
        repeat.version += 1
        repeat.updated_at = now
    await db.commit()
    return await serialize_repeat(db, repeat)


async def topup_repeat(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Совместимость с планировщиком: все уборки серии создаются при её создании."""
    return 0


async def get_schedule_overview(db: AsyncSession, *, now: datetime | None = None) -> dict:
    now = _now(now)
    today = _local_today(now)
    rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.date >= today,
                Cleaning.hidden_from_schedule.is_(False),
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .order_by(Cleaning.date, Cleaning.start_time, Cleaning.id)
        )
    ).scalars().all()
    cleanings = await serialize_summaries(db, list(rows))
    repeats = await list_repeats(db)
    templates = await template_service.list_templates(db)
    return {
        "today": today.isoformat(),
        "templates": templates,
        "repeats": repeats,
        "cleanings": cleanings,
        "server_now": now.isoformat(),
    }


async def get_dashboard(db: AsyncSession, *, now: datetime | None = None) -> dict:
    now = _now(now)
    today = _local_today(now)
    today_rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.date == today,
                Cleaning.hidden_from_schedule.is_(False),
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS, STATUS_COMPLETED]),
            )
            .order_by(Cleaning.start_time, Cleaning.id)
        )
    ).scalars().all()
    upcoming_rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.date > today,
                Cleaning.hidden_from_schedule.is_(False),
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .order_by(Cleaning.date, Cleaning.start_time, Cleaning.id)
            .limit(10)
        )
    ).scalars().all()
    today_summaries = await serialize_summaries(db, list(today_rows))
    upcoming_summaries = await serialize_summaries(db, list(upcoming_rows))
    nearest = today_summaries[0] if today_summaries else (upcoming_summaries[0] if upcoming_summaries else None)
    return {
        "today": today.isoformat(),
        "today_label": day_month(today),
        "nearest": nearest,
        "today_cleaning": today_summaries[0] if today_summaries else None,
        "today_cleanings": today_summaries,
        "upcoming": upcoming_summaries,
        "server_now": now.isoformat(),
    }
