from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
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
    MSG_DATE_BUSY,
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
    Executor,
    Notification,
    ReminderSettings,
    RepeatSkipDate,
    ScheduleSettings,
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
from app.services.template import has_any_item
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


async def _date_occupied(db: AsyncSession, day: date, *, exclude_id: int | None = None) -> bool:
    stmt = select(func.count()).select_from(Cleaning).where(
        Cleaning.date == day, Cleaning.status != STATUS_CANCELLED
    )
    if exclude_id is not None:
        stmt = stmt.where(Cleaning.id != exclude_id)
    return int((await db.execute(stmt)).scalar_one()) > 0


async def _assert_date_free(
    db: AsyncSession, day: date, *, exclude_id: int | None = None
) -> None:
    if await _date_occupied(db, day, exclude_id=exclude_id):
        raise ApiError(409, MSG_DATE_BUSY)


async def _date_skipped(db: AsyncSession, day: date) -> bool:
    return await db.get(RepeatSkipDate, day) is not None


async def _add_skip_date(db: AsyncSession, day: date) -> None:
    if await db.get(RepeatSkipDate, day) is None:
        db.add(RepeatSkipDate(date=day))


async def get_schedule_settings(db: AsyncSession, *, lock: bool = False) -> ScheduleSettings:
    stmt = select(ScheduleSettings).where(ScheduleSettings.id == 1)
    if lock:
        stmt = stmt.with_for_update()
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        row = ScheduleSettings(
            id=1, repeat_active=False, repeat_weekdays=[], default_executor_id=None, version=1
        )
        db.add(row)
        await db.flush()
    return row


async def get_reminder_settings(
    db: AsyncSession, template_id: int | None = None, *, lock: bool = False
) -> ReminderSettings:
    stmt = select(ReminderSettings).order_by(ReminderSettings.id).limit(1)
    if lock:
        stmt = stmt.with_for_update()
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        row = ReminderSettings(text=None, time_minute=16 * 60, version=1)
        db.add(row)
        await db.flush()
    return row


def serialize_reminder_settings(row: ReminderSettings) -> dict:
    return {
        "id": row.id,
        "text": row.text or DEFAULT_REMINDER_TEXT,
        "custom_text": row.text,
        "default_text": DEFAULT_REMINDER_TEXT,
        "time": format_hhmm(row.time_minute),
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
    recipients_all: bool | None = None,
    recipient_ids: list[int] | None = None,
    now: datetime | None = None,
) -> dict:
    now = _now(now)
    row = await get_reminder_settings(db, lock=True)
    if row.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    cleaned = require_length(text, "Текст напоминания", 10, 500)
    minutes = parse_hhmm(time_value)
    row.text = cleaned
    row.time_minute = minutes
    row.version += 1
    row.updated_at = now
    await db.flush()
    today = _local_today(now)
    unsent = (
        await db.execute(
            select(Cleaning).where(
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
    return serialize_reminder_settings(row)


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
    template = await template_service.get_template(db)
    if template["total_items"] == 0:
        raise ApiError(409, MSG_EMPTY_TEMPLATE)
    executor = await _validate_active_executor(db, executor_id)
    start_t = _coerce_start_time(start_time)
    clean_place = _clean_place(place)
    await _assert_date_free(db, day)
    reminder = await get_reminder_settings(db)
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
        raise ApiError(409, MSG_DATE_BUSY) from exc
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
    if cleaning.repeat_managed:
        await _add_skip_date(db, cleaning.date)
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
    if new_date == today and not await template_service.has_any_item(db):
        raise ApiError(409, MSG_EMPTY_TEMPLATE)
    await _assert_date_free(db, new_date, exclude_id=cleaning.id)
    old_date = cleaning.date
    if cleaning.repeat_managed:
        await _add_skip_date(db, old_date)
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
    reminder = await get_reminder_settings(db)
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
        raise ApiError(409, MSG_DATE_BUSY) from exc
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
    template = await template_service.get_template(db)
    if new_executor is not None:
        reminder = await get_reminder_settings(db)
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


async def serialize_repeat_settings(db: AsyncSession, row: ScheduleSettings) -> dict:
    executor = await db.get(Executor, row.default_executor_id) if row.default_executor_id else None
    return {
        "active": bool(row.repeat_active),
        "weekdays": sorted(row.repeat_weekdays or []),
        "default_executor_id": row.default_executor_id,
        "default_executor": (
            {"id": executor.id, "name": executor.name, "is_revoked": executor.is_revoked}
            if executor is not None
            else None
        ),
        "version": row.version,
        "horizon_days": settings.repeat_horizon_days,
    }


async def _new_repeat_cleaning(
    db: AsyncSession,
    *,
    day: date,
    executor_id: int | None,
    time_minute: int,
    now: datetime,
) -> Cleaning:
    template = await template_service.ensure_default_template(db)
    cleaning = _new_cleaning(
        day=day,
        executor_id=executor_id,
        template_id=template.id,
        start_time=time(9, 0),
        place="Офис",
        origin="repeat",
        repeat_managed=True,
        repeat_id=None,
        created_by_user_id=None,
        now=now,
        reminder_due_at=compute_reminder_due(day, time_minute, now),
        executor_task_due_at=compute_reminder_due(day, time_minute, now) if executor_id else None,
    )
    if executor_id is not None:
        cleaning.executor_informed_at = now
    db.add(cleaning)
    await db.flush()
    return cleaning


async def _reassign_old_executor_notice(
    db: AsyncSession, cleaning: Cleaning, old_executor: Executor, now: datetime
) -> None:
    if cleaning.executor_informed_at is not None and old_executor.telegram_chat_id is not None:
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


async def update_repeat(
    db: AsyncSession,
    *,
    weekdays: list[int],
    default_executor_id: int | None,
    expected_version: int,
    now: datetime | None = None,
) -> dict:
    now = _now(now)
    today = local_today()
    try:
        clean_days = sorted({int(d) for d in weekdays})
    except (TypeError, ValueError) as exc:
        raise ApiError(422, "Дни недели: выберите дни с понедельника по воскресенье") from exc
    if not clean_days:
        raise ApiError(422, "Дни недели: выберите хотя бы один день")
    if any(d < 0 or d > 6 for d in clean_days):
        raise ApiError(422, "Дни недели: выберите дни с понедельника по воскресенье")
    schedule = await get_schedule_settings(db, lock=True)
    if schedule.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    await _validate_active_executor(db, default_executor_id)
    if not await has_any_item(db):
        raise ApiError(409, MSG_EMPTY_TEMPLATE)
    old_active = bool(schedule.repeat_active)
    old_days = set(schedule.repeat_weekdays or [])
    old_default = schedule.default_executor_id
    reminder = await get_reminder_settings(db)
    minutes = reminder.time_minute
    new_days = set(clean_days)

    removed = (old_days - new_days) if old_active else set()
    added = (new_days - old_days) if old_active else set(new_days)

    if removed:
        rows = (
            await db.execute(
                select(Cleaning)
                .where(
                    Cleaning.origin == "repeat",
                    Cleaning.repeat_managed.is_(True),
                    Cleaning.status == STATUS_PLANNED,
                    Cleaning.date > today,
                )
                .order_by(Cleaning.date, Cleaning.id)
                .with_for_update()
            )
        ).scalars().all()
        for cleaning in rows:
            if cleaning.date.weekday() in removed:
                await _cancel_cleaning_core(db, cleaning, now=now, hidden_from_schedule=True)

    changed_days = old_days != new_days or not old_active
    schedule.repeat_active = True
    schedule.repeat_weekdays = clean_days
    schedule.default_executor_id = default_executor_id
    schedule.version += 1
    schedule.updated_at = now
    if not old_active:
        schedule.last_topup_date = today
    await db.flush()

    existing_rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.origin == "repeat",
                Cleaning.repeat_managed.is_(True),
                Cleaning.status == STATUS_PLANNED,
                Cleaning.date >= today,
            )
            .order_by(Cleaning.date, Cleaning.id)
            .with_for_update()
        )
    ).scalars().all()
    for cleaning in existing_rows:
        if cleaning.executor_overridden:
            continue
        if cleaning.executor_id == default_executor_id:
            continue
        old_executor = await db.get(Executor, cleaning.executor_id) if cleaning.executor_id else None
        if old_executor is not None:
            await _reassign_old_executor_notice(db, cleaning, old_executor, now)
            await revoke_links_for_cleaning(db, cleaning.id, now=now)
        await cancel_pending(
            db, cleaning.id, kinds=[KIND_EXECUTOR_TASK_LINK, KIND_EXECUTOR_MOVE]
        )
        cleaning.executor_id = default_executor_id
        cleaning.executor_informed_at = None
        cleaning.executor_task_sent_at = None
        cleaning.executor_task_due_at = None
        cleaning.version += 1
        cleaning.updated_at = now
        if default_executor_id is not None:
            cleaning.executor_task_due_at = compute_reminder_due(cleaning.date, minutes, now)

    if added:
        for offset in range(1, settings.repeat_horizon_days + 1):
            day = today + timedelta(days=offset)
            if day.weekday() not in added:
                continue
            if await _date_skipped(db, day):
                continue
            if await _date_occupied(db, day):
                continue
            await _new_repeat_cleaning(
                db,
                day=day,
                executor_id=default_executor_id,
                time_minute=minutes,
                now=now,
            )

    notify_weekdays = default_executor_id is not None and (
        (not old_active) or old_default != default_executor_id or changed_days
    )
    if notify_weekdays:
        executor = await db.get(Executor, default_executor_id)
        if executor is not None and not executor.is_revoked and executor.telegram_chat_id is not None:
            await enqueue(
                db,
                kind=KIND_EXECUTOR_WEEKDAYS,
                text=executor_weekdays_text(clean_days),
                recipient_type="executor",
                chat_id=executor.telegram_chat_id,
                executor_id=executor.id,
                now=now,
            )
            informed_rows = (
                await db.execute(
                    select(Cleaning).where(
                        Cleaning.origin == "repeat",
                        Cleaning.repeat_managed.is_(True),
                        Cleaning.executor_id == executor.id,
                        Cleaning.date >= today,
                        Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
                    )
                )
            ).scalars().all()
            for cleaning in informed_rows:
                if cleaning.executor_informed_at is None:
                    cleaning.executor_informed_at = now
    await db.commit()
    await serialize_repeat_settings(db, schedule)
    return await get_schedule_overview(db, now=now)


async def stop_repeat(
    db: AsyncSession, expected_version: int, *, now: datetime | None = None
) -> dict:
    now = _now(now)
    today = local_today()
    schedule = await get_schedule_settings(db, lock=True)
    if schedule.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    if schedule.repeat_active:
        rows = (
            await db.execute(
                select(Cleaning)
                .where(
                    Cleaning.origin == "repeat",
                    Cleaning.repeat_managed.is_(True),
                    Cleaning.status == STATUS_PLANNED,
                    Cleaning.date > today,
                )
                .order_by(Cleaning.date, Cleaning.id)
                .with_for_update()
            )
        ).scalars().all()
        for cleaning in rows:
            await _cancel_cleaning_core(db, cleaning, now=now, hidden_from_schedule=True)
        schedule.repeat_active = False
        schedule.version += 1
        schedule.updated_at = now
    await db.commit()
    return await get_schedule_overview(db, now=now)


async def topup_repeat(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Ежедневно в 00:05 добавляет дату, ставшую 56-й, с пропуском занятых/отменённых."""
    now = _now(now)
    local = to_local(now)
    if local.time() < time(0, 5):
        return 0
    today = local.date()
    schedule = await get_schedule_settings(db)
    if not schedule.repeat_active or not (schedule.repeat_weekdays or []):
        return 0
    if not await has_any_item(db):
        return 0
    if schedule.last_topup_date is None:
        schedule.last_topup_date = today
        await db.commit()
        return 0
    if schedule.last_topup_date >= today:
        return 0
    reminder = await get_reminder_settings(db)
    executor = (
        await db.get(Executor, schedule.default_executor_id) if schedule.default_executor_id else None
    )
    if executor is not None and executor.is_revoked:
        executor = None
    weekdays = set(schedule.repeat_weekdays or [])
    created = 0
    day_cursor = schedule.last_topup_date + timedelta(days=1)
    while day_cursor <= today:
        boundary = day_cursor + timedelta(days=settings.repeat_horizon_days)
        if boundary > today and boundary.weekday() in weekdays:
            if not await _date_skipped(db, boundary) and not await _date_occupied(db, boundary):
                cleaning = await _new_repeat_cleaning(
                    db,
                    day=boundary,
                    executor_id=executor.id if executor else None,
                    time_minute=reminder.time_minute,
                    now=now,
                )
                cleaning.executor_informed_at = now if executor else None
                created += 1
        day_cursor += timedelta(days=1)
    schedule.last_topup_date = today
    schedule.updated_at = now
    await db.commit()
    return created


async def get_schedule_overview(db: AsyncSession, *, now: datetime | None = None) -> dict:
    now = _now(now)
    today = local_today()
    schedule = await get_schedule_settings(db)
    reminder = await get_reminder_settings(db)
    rows = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.date >= today,
                Cleaning.hidden_from_schedule.is_(False),
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .order_by(Cleaning.date, Cleaning.id)
        )
    ).scalars().all()
    cleanings = await serialize_summaries(db, list(rows))
    return {
        "today": today.isoformat(),
        "repeat": await serialize_repeat_settings(db, schedule),
        "reminder": serialize_reminder_settings(reminder),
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
