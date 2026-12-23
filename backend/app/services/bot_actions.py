from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import (
    BOT_CONNECT_PREFIX,
    EXECUTOR_INVITE_PREFIX,
    STAFF_INVITE_PREFIX,
)
from app.core.security import hash_token
from app.core.timeutils import now_utc
from app.models import BotConnectToken, User
from app.services.executors import handle_executor_name_message, handle_executor_start
from app.services.staff_registration import (
    handle_staff_name_message,
    handle_staff_start,
)

BOT_HELP_TEXT = (
    "Здравствуйте! Этот бот присылает напоминания об уборке офиса. "
    "Подключить его можно в профиле на сайте кнопкой «Подключить бота»."
)
BOT_CONNECTED_TEXT = "Бот подключён. Теперь вы будете получать сообщения."
BOT_CONNECT_INVALID = (
    "Ссылка для подключения больше не действует. "
    "Откройте профиль и нажмите «Подключить бота» ещё раз."
)


async def handle_bot_start(
    db: AsyncSession,
    payload: str,
    telegram_user_id: int,
    telegram_chat_id: int,
    telegram_username: str | None = None,
    *,
    now: datetime | None = None,
) -> str:
    now = now or now_utc()
    payload = (payload or "").strip()
    if payload.startswith(EXECUTOR_INVITE_PREFIX):
        token = payload[len(EXECUTOR_INVITE_PREFIX):]
        return await handle_executor_start(
            db, token, telegram_user_id, telegram_chat_id, now=now
        )
    if payload.startswith(STAFF_INVITE_PREFIX):
        token = payload[len(STAFF_INVITE_PREFIX):]
        return await handle_staff_start(
            db,
            token,
            telegram_user_id,
            telegram_chat_id,
            telegram_username,
            now=now,
        )
    if payload.startswith(BOT_CONNECT_PREFIX):
        token = payload[len(BOT_CONNECT_PREFIX):]
        return await handle_bot_connect(
            db, token, telegram_user_id, telegram_chat_id, now=now
        )
    if not payload:
        user = (
            await db.execute(
                select(User).where(
                    User.telegram_user_id == telegram_user_id,
                    User.is_enabled.is_(True),
                    User.telegram_chat_id.is_not(None),
                )
            )
        ).scalar_one_or_none()
        if user is not None:
            return BOT_CONNECTED_TEXT
    return BOT_HELP_TEXT


async def handle_bot_connect(
    db: AsyncSession,
    raw_token: str,
    telegram_user_id: int,
    telegram_chat_id: int,
    *,
    now: datetime | None = None,
) -> str:
    now = now or now_utc()
    token = (
        await db.execute(
            select(BotConnectToken)
            .where(BotConnectToken.token_hash == hash_token(raw_token or ""))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if token is None:
        return BOT_CONNECT_INVALID
    user = await db.get(User, token.user_id)
    if user is None or user.telegram_user_id != telegram_user_id:
        return BOT_CONNECT_INVALID
    # Повторный Start по уже использованной/просроченной ссылке того же
    # человека — не ошибка: бот уже подключён, отвечаем идемпотентно.
    if user.is_enabled and user.telegram_chat_id is not None:
        if token.used_at is None:
            token.used_at = now
        user.telegram_chat_id = telegram_chat_id
        user.bot_connected_at = user.bot_connected_at or now
        user.updated_at = now
        await db.commit()
        return BOT_CONNECTED_TEXT
    if token.used_at is not None or token.expires_at <= now or not user.is_enabled:
        return BOT_CONNECT_INVALID
    user.telegram_chat_id = telegram_chat_id
    user.bot_connected_at = user.bot_connected_at or now
    user.updated_at = now
    token.used_at = now
    await db.commit()
    return BOT_CONNECTED_TEXT


async def handle_bot_text(
    db: AsyncSession,
    telegram_user_id: int,
    text: str,
    *,
    now: datetime | None = None,
) -> str | None:
    staff_reply = await handle_staff_name_message(
        db, telegram_user_id, text, now=now
    )
    if staff_reply is not None:
        return staff_reply
    return await handle_executor_name_message(db, telegram_user_id, text, now=now)
