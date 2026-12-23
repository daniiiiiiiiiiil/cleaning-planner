from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import (
    EXECUTOR_INVITE_PREFIX,
    EXECUTOR_LINK_PLACEHOLDER,
    KIND_EXECUTOR_ASSIGN_DATE,
    KIND_EXECUTOR_CANCEL,
    KIND_EXECUTOR_REISSUE,
    KIND_EXECUTOR_REPLACED,
    KIND_EXECUTOR_TASK_LINK,
    KIND_EXECUTOR_WEEKDAYS,
    MSG_CONFLICT,
    MSG_INVITE_EXPIRED,
    STATUS_CANCELLED,
    STATUS_IN_PROGRESS,
    STATUS_PLANNED,
)
from app.core.errors import ApiError
from app.core.security import hash_token, new_token, telegram_bot_link
from app.core.timeutils import local_today, now_utc
from app.core.validation import name_key, require_length
from app.models import (
    Cleaning,
    Executor,
    ExecutorInvitation,
    Notification,
    ScheduleSettings,
)
from app.services.access_links import issue_link, revoke_links_for_executor
from app.services.notifications import executor_move_text, executor_task_text, executor_replaced_text
from app.services import template as template_service


def serialize_executor(executor: Executor) -> dict:
    return {
        "id": executor.id,
        "name": executor.name,
        "is_revoked": executor.is_revoked,
        "telegram_connected": executor.telegram_user_id is not None,
        "version": executor.version,
        "created_at": executor.created_at.isoformat() if executor.created_at else None,
    }


async def list_executors(db: AsyncSession) -> list[dict]:
    rows = (await db.execute(select(Executor))).scalars().all()
    ordered = sorted(rows, key=lambda e: (e.is_revoked, e.name.casefold()))
    return [serialize_executor(e) for e in ordered]


async def active_executors(db: AsyncSession) -> list[Executor]:
    rows = (
        await db.execute(select(Executor).where(Executor.is_revoked.is_(False)))
    ).scalars().all()
    return sorted(rows, key=lambda e: e.name.casefold())


async def create_executor_invitation(
    db: AsyncSession, actor_id: int, *, now: datetime | None = None
) -> dict:
    now = now or now_utc()
    if not settings.telegram_bot_username.strip():
        raise ApiError(503, "Telegram-бот не настроен.")
    raw = new_token()
    invitation = ExecutorInvitation(
        token_hash=hash_token(raw),
        created_by_user_id=actor_id,
        created_at=now,
        expires_at=now + timedelta(days=settings.executor_invitation_ttl_days),
    )
    db.add(invitation)
    await db.commit()
    payload = EXECUTOR_INVITE_PREFIX + raw
    return {
        "url": telegram_bot_link(payload),
        "invite_type": "executor",
        "expires_at": invitation.expires_at.isoformat(),
        "ttl_days": settings.executor_invitation_ttl_days,
    }


EXECUTOR_NAME_PROMPT = "Введите имя исполнителя: от 2 до 60 символов."
EXECUTOR_NAME_SAVED = "Имя сохранено. Теперь вы будете получать задания на уборку."


async def handle_executor_start(
    db: AsyncSession,
    raw_token: str,
    telegram_user_id: int,
    telegram_chat_id: int,
    *,
    now: datetime | None = None,
) -> str:
    """Обработка /start exec_<token> в боте. Возвращает текст ответа."""
    now = now or now_utc()
    invitation = (
        await db.execute(
            select(ExecutorInvitation)
            .where(ExecutorInvitation.token_hash == hash_token(raw_token or ""))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if (
        invitation is None
        or invitation.completed_at is not None
        or invitation.expires_at <= now
    ):
        return MSG_INVITE_EXPIRED
    existing = (
        await db.execute(select(Executor).where(Executor.telegram_user_id == telegram_user_id))
    ).scalar_one_or_none()
    if existing is not None:
        return "Этот Telegram уже привязан к исполнителю."
    # Start до ввода имени не расходует приглашение. Повторный/параллельный
    # Start тем же Telegram снова показывает подсказку; незавершённую заявку
    # можно «переоткрыть» с другого Telegram (привязка идёт по последнему
    # Start), а прежнему человеку её текст уже не завершит. used-состояние —
    # только completed_at после успешного ввода имени.
    invitation.started_at = now
    invitation.telegram_user_id = telegram_user_id
    invitation.telegram_chat_id = telegram_chat_id
    await db.commit()
    return EXECUTOR_NAME_PROMPT


async def handle_executor_name_message(
    db: AsyncSession,
    telegram_user_id: int,
    text: str,
    *,
    now: datetime | None = None,
) -> str | None:
    """Ввод имени после Start. None — пользователь не в процессе регистрации."""
    now = now or now_utc()
    invitation = (
        await db.execute(
            select(ExecutorInvitation)
            .where(
                ExecutorInvitation.telegram_user_id == telegram_user_id,
                ExecutorInvitation.started_at.is_not(None),
                ExecutorInvitation.completed_at.is_(None),
            )
            .order_by(ExecutorInvitation.started_at.desc(), ExecutorInvitation.id.desc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if invitation is None:
        return None
    if invitation.expires_at <= now:
        return MSG_INVITE_EXPIRED
    cleaned = (text or "").strip()
    if len(cleaned) < 2 or len(cleaned) > 60:
        return "Имя: от 2 до 60 символов"
    existing_tg = (
        await db.execute(select(Executor).where(Executor.telegram_user_id == telegram_user_id))
    ).scalar_one_or_none()
    if existing_tg is not None:
        return MSG_INVITE_EXPIRED
    key = name_key(cleaned)
    duplicate = (
        await db.execute(select(Executor).where(Executor.name_key == key))
    ).scalar_one_or_none()
    if duplicate is not None:
        return "Имя: такое имя уже есть среди исполнителей"
    executor = Executor(
        name=cleaned,
        name_key=key,
        telegram_user_id=telegram_user_id,
        telegram_chat_id=invitation.telegram_chat_id,
        is_revoked=False,
        created_at=now,
        updated_at=now,
    )
    db.add(executor)
    await db.flush()
    invitation.completed_at = now
    invitation.executor_id = executor.id
    await db.commit()
    return EXECUTOR_NAME_SAVED


async def revoke_executor(
    db: AsyncSession, executor_id: int, expected_version: int, *, now: datetime | None = None
) -> dict:
    now = now or now_utc()
    executor = (
        await db.execute(select(Executor).where(Executor.id == executor_id).with_for_update())
    ).scalar_one_or_none()
    if executor is None:
        raise ApiError(404, "Исполнитель не найден.")
    if executor.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    if not executor.is_revoked:
        executor.is_revoked = True
        executor.revoked_at = now
        executor.version += 1
        executor.updated_at = now
        await revoke_links_for_executor(db, executor.id, now=now)
        await db.execute(
            update(Notification)
            .where(
                Notification.executor_id == executor.id,
                Notification.recipient_type == "executor",
                Notification.status == "pending",
            )
            .values(status="cancelled", last_error="Ссылка исполнителя отозвана")
        )
        defaults = (
            await db.execute(select(ScheduleSettings).where(ScheduleSettings.default_executor_id == executor.id))
        ).scalars().all()
        for row in defaults:
            row.default_executor_id = None
            row.version += 1
            row.updated_at = now
    await db.commit()
    return serialize_executor(executor)


async def reissue_executor(
    db: AsyncSession, executor_id: int, expected_version: int, *, now: datetime | None = None
) -> dict:
    """«Выдать новую ссылку»: вернуть доступ и отправить новые ссылки на назначенные уборки."""
    now = now or now_utc()
    executor = (
        await db.execute(select(Executor).where(Executor.id == executor_id).with_for_update())
    ).scalar_one_or_none()
    if executor is None:
        raise ApiError(404, "Исполнитель не найден.")
    if executor.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    executor.is_revoked = False
    executor.revoked_at = None
    executor.version += 1
    executor.updated_at = now
    today = local_today()
    cleanings = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.executor_id == executor.id,
                Cleaning.date >= today,
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .order_by(Cleaning.date, Cleaning.id)
            .with_for_update()
        )
    ).scalars().all()
    sent = 0
    for cleaning in cleanings:
        await issue_link(db, cleaning.id, executor.id, now=now)
        await db.flush()
        template = await template_service.get_template(db, cleaning.template_id)
        notification = await _enqueue_executor(
            db,
            executor,
            kind=KIND_EXECUTOR_REISSUE,
            text=executor_task_text(
                cleaning.date,
                EXECUTOR_LINK_PLACEHOLDER,
                start_time=cleaning.start_time.strftime("%H:%M"),
                place=cleaning.place,
                executor_name=executor.name,
                zones=template["zones"],
            ),
            cleaning_id=cleaning.id,
            now=now,
        )
        if notification is not None:
            sent += 1
        cleaning.executor_task_sent_at = now
        cleaning.executor_informed_at = cleaning.executor_informed_at or now
    await db.commit()
    result = serialize_executor(executor)
    result["links_sent"] = sent
    return result


async def _enqueue_executor(
    db: AsyncSession,
    executor: Executor,
    *,
    kind: str,
    text: str,
    cleaning_id: int | None = None,
    dedupe_key: str | None = None,
    now: datetime | None = None,
) -> Notification | None:
    from app.services.notifications import enqueue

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
