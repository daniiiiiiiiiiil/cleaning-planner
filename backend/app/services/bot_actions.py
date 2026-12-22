from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import BOT_CONNECT_PREFIX, EXECUTOR_INVITE_PREFIX
from app.core.security import hash_token
from app.core.timeutils import now_utc
from app.models import BotConnectToken, User
from app.services.executors import handle_executor_name_message, handle_executor_start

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
    if payload.startswith(BOT_CONNECT_PREFIX):
        token = payload[len(BOT_CONNECT_PREFIX):]
        return await handle_bot_connect(
            db, token, telegram_user_id, telegram_chat_id, now=now
        )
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
    if token is None or token.used_at is not None or token.expires_at <= now:
        return BOT_CONNECT_INVALID
    user = await db.get(User, token.user_id)
    if (
        user is None
        or not user.is_enabled
        or user.telegram_user_id != telegram_user_id
    ):
        return BOT_CONNECT_INVALID
    user.telegram_chat_id = telegram_chat_id
    user.bot_connected_at = now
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
    return await handle_executor_name_message(db, telegram_user_id, text, now=now)
