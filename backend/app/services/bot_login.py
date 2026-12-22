"""Вход на сайт через бота: без домена, работает и на localhost."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.security import hash_token, new_token, telegram_bot_link
from app.core.timeutils import now_utc
from app.models import BotLoginRequest

LOGIN_PREFIX = "login_"
TTL = timedelta(minutes=5)
MSG_EXPIRED = "Ссылка для входа устарела. Начните вход заново."


async def start(db: AsyncSession) -> dict:
    now = now_utc()
    code, secret = new_token(), new_token()
    url = telegram_bot_link(LOGIN_PREFIX + code)
    await db.execute(delete(BotLoginRequest).where(BotLoginRequest.expires_at <= now))
    db.add(BotLoginRequest(code_hash=hash_token(code), secret_hash=hash_token(secret), expires_at=now + TTL))
    await db.commit()
    return {"secret": secret, "url": url}


async def get_by_secret(db: AsyncSession, secret: str, *, now: datetime | None = None) -> BotLoginRequest:
    request = (
        await db.execute(
            select(BotLoginRequest).where(
                BotLoginRequest.secret_hash == hash_token(secret),
                BotLoginRequest.expires_at > (now or now_utc()),
            )
        )
    ).scalar_one_or_none()
    if request is None:
        raise ApiError(410, MSG_EXPIRED)
    return request


async def identity_for(db: AsyncSession, secret: str, *, now: datetime) -> dict:
    request = await get_by_secret(db, secret, now=now)
    if request.telegram_user_id is None:
        raise ApiError(401, "Вход ещё не подтверждён в боте.")
    return {
        "telegram_user_id": request.telegram_user_id,
        "username": request.telegram_username,
        "nonce": request.secret_hash,  # повторно войти по тому же секрету нельзя
        "kind": "bot",
    }


async def confirm(db: AsyncSession, code: str, telegram_user_id: int, username: str | None) -> bool:
    result = await db.execute(
        update(BotLoginRequest)
        .where(
            BotLoginRequest.code_hash == hash_token(code),
            BotLoginRequest.expires_at > now_utc(),
            BotLoginRequest.telegram_user_id.is_(None),
        )
        .values(telegram_user_id=telegram_user_id, telegram_username=username)
    )
    await db.commit()
    return result.rowcount == 1
