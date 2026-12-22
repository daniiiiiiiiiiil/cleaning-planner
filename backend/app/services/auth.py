from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import (
    LOGIN_LINK_PREFIX,
    LOGIN_STATUS_CANCELLED,
    LOGIN_STATUS_CONFIRMED,
    LOGIN_STATUS_CONSUMED,
    LOGIN_STATUS_DENIED,
    LOGIN_STATUS_EXPIRED,
    LOGIN_STATUS_PENDING,
    MSG_ACCESS_ONLY_STAFF,
    MSG_INVITE_EXPIRED,
    MSG_LOGIN_CONFIRMED,
    MSG_LOGIN_LINK_CANCELLED,
    MSG_LOGIN_LINK_EXPIRED,
    MSG_LOGIN_LINK_INVALID,
    MSG_LOGIN_LINK_USED,
    MSG_TELEGRAM_LOGIN_NOT_CONFIGURED,
    ROLE_CLEANING,
    ROLE_LABELS,
)
from app.core.errors import ApiError
from app.core.security import hash_token, new_token, telegram_bot_link
from app.core.validation import name_key, require_length
from app.models import (
    BotConnectToken,
    PendingRegistration,
    StaffInvitation,
    TelegramAuthNonce,
    TelegramLoginRequest,
    User,
    UserRole,
    UserSession,
)
from app.core.timeutils import now_utc

MAX_NAME_LENGTH = 60
MAX_NAME_MESSAGE = "Имя: от 2 до 60 символов"


def _now(now: datetime | None) -> datetime:
    return now or now_utc()


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _validate_auth_date(auth_date_raw, now: datetime) -> int:
    try:
        auth_date = int(auth_date_raw)
    except (TypeError, ValueError) as exc:
        raise ApiError(401, "Не удалось проверить данные Telegram.") from exc
    current = int(_as_utc(now).timestamp())
    if current - auth_date > settings.telegram_auth_max_age_seconds:
        raise ApiError(401, "Срок данных Telegram истёк. Войдите ещё раз.")
    if auth_date - current > 60:
        raise ApiError(401, "Не удалось проверить данные Telegram.")
    return auth_date


def verify_widget_data(data: dict, now: datetime | None = None) -> dict:
    """Проверка подписи Telegram Login Widget (HMAC-SHA256)."""
    now = _now(now)
    bot_token = settings.telegram_bot_token
    if not bot_token:
        raise ApiError(503, "Вход через Telegram не настроен.")
    if not isinstance(data, dict) or not data.get("hash"):
        raise ApiError(401, "Не удалось проверить данные Telegram.")
    provided_hash = str(data.get("hash"))
    pairs = sorted((str(k), str(v)) for k, v in data.items() if k != "hash" and v is not None)
    check_string = "\n".join(f"{k}={v}" for k, v in pairs)
    secret_key = hashlib.sha256(bot_token.encode("utf-8")).digest()
    expected = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, provided_hash.lower()):
        raise ApiError(401, "Не удалось проверить данные Telegram.")
    auth_date = _validate_auth_date(data.get("auth_date"), now)
    try:
        telegram_id = int(data["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ApiError(401, "Не удалось проверить данные Telegram.") from exc
    return {
        "telegram_user_id": telegram_id,
        "username": str(data.get("username")) if data.get("username") else None,
        "auth_date": auth_date,
        "nonce": expected,
        "kind": "widget",
    }


def verify_webapp_init_data(init_data: str, now: datetime | None = None) -> dict:
    """Проверка Telegram WebApp initData (секрет выводится из токена бота)."""
    now = _now(now)
    bot_token = settings.telegram_bot_token
    if not bot_token:
        raise ApiError(503, "Вход через Telegram не настроен.")
    if not init_data:
        raise ApiError(401, "Не удалось проверить данные Telegram.")
    parsed = parse_qsl(init_data, keep_blank_values=True)
    data = dict(parsed)
    provided_hash = data.get("hash")
    if not provided_hash:
        raise ApiError(401, "Не удалось проверить данные Telegram.")
    pairs = sorted((k, v) for k, v in data.items() if k != "hash")
    check_string = "\n".join(f"{k}={v}" for k, v in pairs)
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, provided_hash.lower()):
        raise ApiError(401, "Не удалось проверить данные Telegram.")
    auth_date = _validate_auth_date(data.get("auth_date"), now)
    try:
        user_payload = json.loads(data.get("user") or "{}")
        telegram_id = int(user_payload["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ApiError(401, "Не удалось проверить данные Telegram.") from exc
    return {
        "telegram_user_id": telegram_id,
        "username": user_payload.get("username"),
        "auth_date": auth_date,
        "nonce": expected,
        "kind": "webapp",
    }


async def _register_nonce(db: AsyncSession, identity: dict, now: datetime) -> None:
    digest = hash_token(f"{identity['kind']}:{identity['nonce']}")
    existing = await db.get(TelegramAuthNonce, digest)
    if existing is not None:
        raise ApiError(401, "Данные Telegram уже использованы. Войдите ещё раз.")
    nonce = TelegramAuthNonce(
        digest=digest,
        used_at=now,
        expires_at=now + timedelta(seconds=max(settings.telegram_auth_max_age_seconds, 60) * 2),
    )
    db.add(nonce)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ApiError(401, "Данные Telegram уже использованы. Войдите ещё раз.") from exc


async def create_session(
    db: AsyncSession,
    user: User,
    *,
    ip: str | None = None,
    user_agent: str | None = None,
    now: datetime | None = None,
) -> str:
    now = _now(now)
    raw = new_token()
    session = UserSession(
        user_id=user.id,
        token_hash=hash_token(raw),
        created_at=now,
        last_activity_at=now,
        expires_at=now + timedelta(days=settings.session_ttl_days),
        ip=ip,
        user_agent=(user_agent or "")[:255] or None,
    )
    db.add(session)
    await db.flush()
    return raw


async def resolve_session(
    db: AsyncSession, raw: str | None, *, now: datetime | None = None
) -> tuple[User, UserSession] | None:
    if not raw:
        return None
    now = _now(now)
    session = (
        await db.execute(select(UserSession).where(UserSession.token_hash == hash_token(raw)))
    ).scalar_one_or_none()
    if session is None or session.revoked_at is not None:
        return None
    if _as_utc(session.expires_at) <= now:
        return None
    user = await db.get(User, session.user_id)
    if user is None or not user.is_enabled:
        return None
    # Скользящая сессия: 30 дней с последнего действия.
    session.last_activity_at = now
    session.expires_at = now + timedelta(days=settings.session_ttl_days)
    return user, session


async def revoke_session_by_token(db: AsyncSession, raw: str | None, now: datetime | None = None) -> None:
    if not raw:
        return
    await db.execute(
        update(UserSession)
        .where(UserSession.token_hash == hash_token(raw), UserSession.revoked_at.is_(None))
        .values(revoked_at=_now(now))
    )


async def revoke_all_sessions(db: AsyncSession, user_id: int, now: datetime | None = None) -> None:
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=_now(now))
    )


def _invitation_is_valid(invitation: StaffInvitation, now: datetime) -> bool:
    return (
        invitation.used_at is None
        and _as_utc(invitation.expires_at) > now
    )


async def get_staff_invitation(db: AsyncSession, raw_token: str) -> StaffInvitation | None:
    return (
        await db.execute(
            select(StaffInvitation).where(StaffInvitation.token_hash == hash_token(raw_token))
        )
    ).scalar_one_or_none()


async def assert_staff_invitation_valid(db: AsyncSession, raw_token: str | None) -> None:
    if not raw_token:
        raise ApiError(410, MSG_INVITE_EXPIRED)
    invitation = await get_staff_invitation(db, raw_token)
    if invitation is None or not _invitation_is_valid(invitation, now_utc()):
        raise ApiError(410, MSG_INVITE_EXPIRED)


async def start_telegram_auth(
    db: AsyncSession,
    *,
    init_data: str | None = None,
    widget: dict | None = None,
    invite_token: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Проверить данные Telegram, защититься от повтора, войти или начать регистрацию."""
    now = _now(now)
    if init_data:
        identity = verify_webapp_init_data(init_data, now=now)
    elif widget:
        identity = verify_widget_data(widget, now=now)
    else:
        raise ApiError(422, "Не переданы данные Telegram.")
    await _register_nonce(db, identity, now)

    user = (
        await db.execute(select(User).where(User.telegram_user_id == identity["telegram_user_id"]))
    ).scalar_one_or_none()
    if user is not None:
        if not user.is_enabled:
            raise ApiError(403, MSG_ACCESS_ONLY_STAFF)
        if invite_token:
            invitation = await get_staff_invitation(db, invite_token)
            if invitation is not None and _invitation_is_valid(invitation, now):
                invitation.used_at = now
                invitation.used_by_user_id = user.id
                await db.commit()
        if identity.get("username"):
            user.telegram_username = identity["username"]
            await db.commit()
        return {"status": "authenticated", "user_id": user.id}

    if not invite_token:
        raise ApiError(403, MSG_ACCESS_ONLY_STAFF)
    invitation = await get_staff_invitation(db, invite_token)
    if invitation is None or not _invitation_is_valid(invitation, now):
        raise ApiError(410, MSG_INVITE_EXPIRED)
    pending_raw = new_token()
    pending = PendingRegistration(
        token_hash=hash_token(pending_raw),
        invitation_id=invitation.id,
        telegram_user_id=identity["telegram_user_id"],
        telegram_username=identity.get("username"),
        created_at=now,
        expires_at=now + timedelta(minutes=settings.pending_registration_ttl_minutes),
    )
    db.add(pending)
    await db.commit()
    return {"status": "registration_required", "registration_token": pending_raw}


async def complete_registration(
    db: AsyncSession,
    *,
    registration_token: str,
    full_name: str,
    ip: str | None = None,
    user_agent: str | None = None,
    now: datetime | None = None,
) -> tuple[User, str]:
    now = _now(now)
    cleaned = require_length(full_name, "Имя", 2, MAX_NAME_LENGTH)
    pending = (
        await db.execute(
            select(PendingRegistration)
            .where(PendingRegistration.token_hash == hash_token(registration_token or ""))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if pending is None or pending.completed_at is not None or _as_utc(pending.expires_at) <= now:
        raise ApiError(410, MSG_INVITE_EXPIRED)
    invitation = (
        await db.execute(
            select(StaffInvitation)
            .where(StaffInvitation.id == pending.invitation_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if invitation is None or not _invitation_is_valid(invitation, now):
        raise ApiError(410, MSG_INVITE_EXPIRED)
    existing_user = (
        await db.execute(select(User).where(User.telegram_user_id == pending.telegram_user_id))
    ).scalar_one_or_none()
    if existing_user is not None:
        raise ApiError(410, MSG_INVITE_EXPIRED)
    key = name_key(cleaned)
    duplicate = (await db.execute(select(User).where(User.name_key == key))).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Имя: такой человек уже есть, добавьте отчество")
    user = User(
        telegram_user_id=pending.telegram_user_id,
        telegram_username=pending.telegram_username,
        full_name=cleaned,
        name_key=key,
        is_enabled=True,
        telegram_chat_id=pending.telegram_chat_id,
        bot_connected_at=now if pending.telegram_chat_id is not None else None,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    await db.flush()
    invitation.used_at = now
    invitation.used_by_user_id = user.id
    pending.completed_at = now
    raw_session = await create_session(db, user, ip=ip, user_agent=user_agent, now=now)
    await db.commit()
    return user, raw_session


def _bind_login_chat(user: User, chat_id: int | None, now: datetime) -> None:
    """Deep-link вход означает, что человек только что нажал Start в боте.

    Поэтому его Chat ID можно привязать сразу — он уже открыл диалог с ботом.
    Это не отменяет кнопку «Подключить бота» для тех, кто вошёл иначе.
    """
    if chat_id is None:
        return
    user.telegram_chat_id = chat_id
    if user.bot_connected_at is None:
        user.bot_connected_at = now
    user.updated_at = now


async def create_telegram_login_request(
    db: AsyncSession,
    *,
    invite_token: str | None = None,
    ip: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Создать одноразовую deep-link заявку входа. Возвращает ссылку и токен опроса."""
    now = _now(now)
    username = settings.telegram_bot_username.strip().lstrip("@")
    if not username:
        raise ApiError(503, MSG_TELEGRAM_LOGIN_NOT_CONFIGURED)
    invitation_id: int | None = None
    if invite_token:
        invitation = await get_staff_invitation(db, invite_token)
        if invitation is None or not _invitation_is_valid(invitation, now):
            raise ApiError(410, MSG_INVITE_EXPIRED)
        invitation_id = invitation.id
    raw = new_token()
    ttl = max(int(settings.telegram_login_ttl_seconds), 30)
    request = TelegramLoginRequest(
        token_hash=hash_token(raw),
        status=LOGIN_STATUS_PENDING,
        invitation_id=invitation_id,
        created_at=now,
        expires_at=now + timedelta(seconds=ttl),
        ip=ip,
    )
    db.add(request)
    await db.commit()
    payload = LOGIN_LINK_PREFIX + raw
    return {
        "status": LOGIN_STATUS_PENDING,
        "token": raw,
        "url": telegram_bot_link(payload),
        "tg_url": f"tg://resolve?domain={username}&start={payload}",
        "bot_username": username,
        "expires_at": request.expires_at.isoformat(),
        "expires_in_seconds": ttl,
        "poll_interval_ms": int(settings.telegram_login_poll_interval_ms),
    }


def _login_link_reply_for_status(status: str) -> str:
    if status == LOGIN_STATUS_CANCELLED:
        return MSG_LOGIN_LINK_CANCELLED
    if status == LOGIN_STATUS_EXPIRED:
        return MSG_LOGIN_LINK_EXPIRED
    if status in (LOGIN_STATUS_CONSUMED, LOGIN_STATUS_CONFIRMED, LOGIN_STATUS_DENIED):
        return MSG_LOGIN_LINK_USED
    return MSG_LOGIN_LINK_INVALID


async def confirm_telegram_login(
    db: AsyncSession,
    raw_token: str,
    *,
    telegram_user_id: int,
    telegram_chat_id: int,
    telegram_username: str | None = None,
    now: datetime | None = None,
) -> str:
    """Обработка /start login_<token> в боте. Возвращает текст ответа боту."""
    now = _now(now)
    request = (
        await db.execute(
            select(TelegramLoginRequest)
            .where(TelegramLoginRequest.token_hash == hash_token(raw_token or ""))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if request is None:
        return MSG_LOGIN_LINK_INVALID
    if request.status != LOGIN_STATUS_PENDING:
        return _login_link_reply_for_status(request.status)
    if _as_utc(request.expires_at) <= now:
        request.status = LOGIN_STATUS_EXPIRED
        await db.commit()
        return MSG_LOGIN_LINK_EXPIRED
    request.status = LOGIN_STATUS_CONFIRMED
    request.confirmed_at = now
    request.telegram_user_id = telegram_user_id
    request.telegram_chat_id = telegram_chat_id
    request.telegram_username = telegram_username
    await db.commit()
    return MSG_LOGIN_CONFIRMED


async def poll_telegram_login(
    db: AsyncSession,
    raw_token: str,
    *,
    ip: str | None = None,
    user_agent: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Опрос статуса заявки. При confirmed одноразово выдаёт сессию/токен регистрации."""
    now = _now(now)
    request = (
        await db.execute(
            select(TelegramLoginRequest)
            .where(TelegramLoginRequest.token_hash == hash_token(raw_token or ""))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if request is None:
        raise ApiError(410, MSG_LOGIN_LINK_INVALID)

    if request.status == LOGIN_STATUS_PENDING:
        if _as_utc(request.expires_at) <= now:
            request.status = LOGIN_STATUS_EXPIRED
            await db.commit()
            raise ApiError(410, MSG_LOGIN_LINK_EXPIRED)
        return {
            "status": LOGIN_STATUS_PENDING,
            "expires_at": request.expires_at.isoformat(),
        }
    if request.status == LOGIN_STATUS_CANCELLED:
        raise ApiError(410, MSG_LOGIN_LINK_CANCELLED)
    if request.status == LOGIN_STATUS_EXPIRED:
        raise ApiError(410, MSG_LOGIN_LINK_EXPIRED)
    if request.status == LOGIN_STATUS_CONSUMED:
        raise ApiError(410, MSG_LOGIN_LINK_USED)
    if request.status == LOGIN_STATUS_DENIED:
        raise ApiError(403, MSG_ACCESS_ONLY_STAFF)
    if request.status != LOGIN_STATUS_CONFIRMED:
        raise ApiError(410, MSG_LOGIN_LINK_INVALID)
    if _as_utc(request.expires_at) <= now:
        request.status = LOGIN_STATUS_EXPIRED
        await db.commit()
        raise ApiError(410, MSG_LOGIN_LINK_EXPIRED)

    user = (
        await db.execute(
            select(User).where(User.telegram_user_id == request.telegram_user_id)
        )
    ).scalar_one_or_none()
    if user is not None:
        if not user.is_enabled:
            request.status = LOGIN_STATUS_DENIED
            request.consumed_at = now
            await db.commit()
            raise ApiError(403, MSG_ACCESS_ONLY_STAFF)
        if request.invitation_id is not None:
            invitation = await db.get(StaffInvitation, request.invitation_id)
            if invitation is not None and _invitation_is_valid(invitation, now):
                invitation.used_at = now
                invitation.used_by_user_id = user.id
        if request.telegram_username:
            user.telegram_username = request.telegram_username
        _bind_login_chat(user, request.telegram_chat_id, now)
        request.status = LOGIN_STATUS_CONSUMED
        request.consumed_at = now
        request.user_id = user.id
        raw_session = await create_session(
            db, user, ip=ip, user_agent=user_agent, now=now
        )
        await db.commit()
        return {
            "status": "authenticated",
            "user_id": user.id,
            "session_token": raw_session,
        }

    invitation = None
    if request.invitation_id is not None:
        invitation = (
            await db.execute(
                select(StaffInvitation)
                .where(StaffInvitation.id == request.invitation_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if invitation is None or not _invitation_is_valid(invitation, now):
            request.status = LOGIN_STATUS_DENIED
            request.consumed_at = now
            await db.commit()
            raise ApiError(410, MSG_INVITE_EXPIRED)
    else:
        request.status = LOGIN_STATUS_DENIED
        request.consumed_at = now
        await db.commit()
        raise ApiError(403, MSG_ACCESS_ONLY_STAFF)

    pending_raw = new_token()
    pending = PendingRegistration(
        token_hash=hash_token(pending_raw),
        invitation_id=invitation.id,
        telegram_user_id=request.telegram_user_id or 0,
        telegram_username=request.telegram_username,
        telegram_chat_id=request.telegram_chat_id,
        created_at=now,
        expires_at=now + timedelta(minutes=settings.pending_registration_ttl_minutes),
    )
    db.add(pending)
    request.status = LOGIN_STATUS_CONSUMED
    request.consumed_at = now
    await db.commit()
    return {"status": "registration_required", "registration_token": pending_raw}


async def cancel_telegram_login_request(
    db: AsyncSession, raw_token: str, *, now: datetime | None = None
) -> bool:
    """Отменить ещё не использованную заявку входа (например, пользователь закрыл окно)."""
    now = _now(now)
    request = (
        await db.execute(
            select(TelegramLoginRequest)
            .where(TelegramLoginRequest.token_hash == hash_token(raw_token or ""))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if request is None:
        return False
    if request.status in (LOGIN_STATUS_PENDING, LOGIN_STATUS_CONFIRMED):
        request.status = LOGIN_STATUS_CANCELLED
        request.cancelled_at = now
        await db.commit()
        return True
    return False


async def create_bot_connect_link(
    db: AsyncSession, user: User, now: datetime | None = None
) -> str:
    from app.core.security import telegram_bot_link

    now = _now(now)
    if not settings.telegram_bot_username.strip():
        raise ApiError(503, "Подключение бота не настроено.")
    # Старые неиспользованные ссылки подключения отзываем.
    await db.execute(
        update(BotConnectToken)
        .where(BotConnectToken.user_id == user.id, BotConnectToken.used_at.is_(None))
        .values(used_at=now)
    )
    raw = new_token()
    token = BotConnectToken(
        user_id=user.id,
        token_hash=hash_token(raw),
        created_at=now,
        expires_at=now + timedelta(minutes=settings.bot_connect_ttl_minutes),
    )
    db.add(token)
    await db.commit()
    return telegram_bot_link("connect_" + raw)


async def user_roles(db: AsyncSession, user_id: int) -> list[str]:
    rows = (
        await db.execute(select(UserRole.role).where(UserRole.user_id == user_id))
    ).scalars()
    return sorted(rows)


async def user_public(db: AsyncSession, user: User) -> dict:
    roles = await user_roles(db, user.id)
    return {
        "id": user.id,
        "full_name": user.full_name,
        "telegram_username": user.telegram_username,
        "is_enabled": user.is_enabled,
        "is_system_admin": user.is_system_admin,
        "bot_connected": user.telegram_chat_id is not None,
        "roles": roles,
        "role_labels": [ROLE_LABELS[r] for r in roles if r in ROLE_LABELS],
        "is_cleaning_responsible": ROLE_CLEANING in roles,
        "version": user.version,
    }
