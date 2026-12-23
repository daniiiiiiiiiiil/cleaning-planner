"""Регистрация сотрудников по одноразовой ссылке в Telegram-бот.

Ссылка создаётся в ``users.create_staff_invitation``. Бот различает шаги по
полям ``StaffInvitation``: ``/start`` фиксирует Telegram и просит имя, следующее
текстовое сообщение создаёт пользователя. Это заменяет прежнюю веб-регистрацию.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import MSG_ACCESS_ONLY_STAFF, MSG_INVITE_EXPIRED, MSG_NAME_EXISTS
from app.core.security import hash_token
from app.core.timeutils import now_utc
from app.core.validation import name_key
from app.models import StaffInvitation, User
from app.services.auth import _assign_invitation_role

MAX_NAME_LENGTH = 60
STAFF_NAME_PROMPT = "Введите имя и фамилию: от 2 до 60 символов."
STAFF_NAME_INVALID = "Имя: от 2 до 60 символов"


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _site_message(prefix: str) -> str:
    return f"{prefix} Сайт: {settings.public_base_url.rstrip('/')}/"


STAFF_REGISTERED_TEXT = "Готово! Вы зарегистрированы."


async def _user_by_telegram(db: AsyncSession, telegram_user_id: int) -> User | None:
    return (
        await db.execute(select(User).where(User.telegram_user_id == telegram_user_id))
    ).scalar_one_or_none()


async def _connect_and_consume(
    db: AsyncSession,
    invitation: StaffInvitation,
    user: User,
    *,
    telegram_chat_id: int,
    telegram_username: str | None,
    now: datetime,
) -> None:
    """Подключить бота существующему человеку, выдать роль и закрыть ссылку."""
    invitation.started_at = invitation.started_at or now
    invitation.telegram_user_id = user.telegram_user_id
    invitation.telegram_chat_id = telegram_chat_id
    if telegram_username:
        invitation.telegram_username = telegram_username
        user.telegram_username = telegram_username
    invitation.used_at = now
    invitation.used_by_user_id = user.id
    if user.is_enabled:
        user.telegram_chat_id = telegram_chat_id
        if user.bot_connected_at is None:
            user.bot_connected_at = now
        await _assign_invitation_role(db, invitation, user, now)
    user.updated_at = now


async def handle_staff_start(
    db: AsyncSession,
    raw_token: str,
    telegram_user_id: int,
    telegram_chat_id: int,
    telegram_username: str | None = None,
    *,
    now: datetime | None = None,
) -> str:
    """Обработать ``/start invite_<token>``. Возвращает текст ответа бота."""
    now = now or now_utc()
    invitation = (
        await db.execute(
            select(StaffInvitation)
            .where(StaffInvitation.token_hash == hash_token(raw_token or ""))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if (
        invitation is None
        or invitation.used_at is not None
        or _as_utc(invitation.expires_at) <= now
    ):
        return MSG_INVITE_EXPIRED
    existing = await _user_by_telegram(db, telegram_user_id)
    if existing is not None:
        await _connect_and_consume(
            db,
            invitation,
            existing,
            telegram_chat_id=telegram_chat_id,
            telegram_username=telegram_username,
            now=now,
        )
        await db.commit()
        if not existing.is_enabled:
            return MSG_ACCESS_ONLY_STAFF
        return _site_message("Бот подключён. Вы уже зарегистрированы.")

    # Пока имя не введено, приглашение НЕ считается использованным. Повторный
    # Start тем же Telegram просто снова показывает подсказку (таймер/сообщение
    # могли потеряться). Если ссылку передумал открывать другой человек, он
    # перехватывает незавершённую заявку; старый Telegram после этого уже не
    # сможет завершить её своим текстом. Одноразовость фиксируется в used_at
    # только после успешного ввода имени.
    invitation.started_at = now
    invitation.telegram_user_id = telegram_user_id
    invitation.telegram_chat_id = telegram_chat_id
    invitation.telegram_username = telegram_username
    await db.commit()
    return STAFF_NAME_PROMPT


async def handle_staff_name_message(
    db: AsyncSession,
    telegram_user_id: int,
    text: str,
    *,
    now: datetime | None = None,
) -> str | None:
    """Завершить регистрацию после ввода имени. None — человек не в процессе."""
    now = now or now_utc()
    invitation = (
        await db.execute(
            select(StaffInvitation)
            .where(
                StaffInvitation.telegram_user_id == telegram_user_id,
                StaffInvitation.started_at.is_not(None),
                StaffInvitation.used_at.is_(None),
            )
            .order_by(StaffInvitation.started_at.desc(), StaffInvitation.id.desc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if invitation is None:
        return None
    if _as_utc(invitation.expires_at) <= now:
        return MSG_INVITE_EXPIRED

    # Пользователь мог успеть появиться между /start и сообщением (например,
    # повторная доставка или параллельный вход). Второго человека не создаём.
    existing = await _user_by_telegram(db, telegram_user_id)
    if existing is not None:
        await _connect_and_consume(
            db,
            invitation,
            existing,
            telegram_chat_id=invitation.telegram_chat_id or telegram_user_id,
            telegram_username=invitation.telegram_username,
            now=now,
        )
        await db.commit()
        if not existing.is_enabled:
            return MSG_ACCESS_ONLY_STAFF
        return _site_message("Бот подключён. Вы уже зарегистрированы.")

    cleaned = (text or "").strip()
    if len(cleaned) < 2 or len(cleaned) > MAX_NAME_LENGTH:
        return STAFF_NAME_INVALID
    key = name_key(cleaned)
    duplicate = (
        await db.execute(select(User).where(User.name_key == key))
    ).scalar_one_or_none()
    if duplicate is not None:
        # Приглашение остаётся открытым: человек может добавить отчество и
        # повторить сообщение.
        return MSG_NAME_EXISTS

    user = User(
        telegram_user_id=telegram_user_id,
        telegram_username=invitation.telegram_username,
        telegram_chat_id=invitation.telegram_chat_id or telegram_user_id,
        bot_connected_at=now,
        full_name=cleaned,
        name_key=key,
        is_enabled=True,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    await db.flush()
    await _assign_invitation_role(db, invitation, user, now)
    invitation.used_at = now
    invitation.used_by_user_id = user.id
    await db.commit()
    return _site_message(STAFF_REGISTERED_TEXT)
