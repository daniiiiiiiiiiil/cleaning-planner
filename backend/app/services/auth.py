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
    MSG_ACCESS_ONLY_STAFF,
    MSG_INVITE_EXPIRED,
    ROLE_CLEANING,
    ROLE_LABELS,
    SPECIAL_ROLES,
)
from app.core.errors import ApiError
from app.core.security import hash_token, new_token
from app.core.validation import name_key, require_length
from app.models import (
    BotConnectToken,
    PendingRegistration,
    StaffInvitation,
    TelegramAuthNonce,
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


async def _assign_invitation_role(
    db: AsyncSession, invitation: StaffInvitation, user: User, now: datetime
) -> None:
    role = invitation.role_code
    if not role or role not in SPECIAL_ROLES or not user.is_enabled:
        return
    existing = (
        await db.execute(
            select(UserRole).where(UserRole.user_id == user.id, UserRole.role == role)
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(UserRole(user_id=user.id, role=role, created_at=now))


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
    bot_secret: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Проверить данные Telegram, защититься от повтора, войти или начать регистрацию."""
    now = _now(now)
    if init_data:
        identity = verify_webapp_init_data(init_data, now=now)
    elif widget:
        identity = verify_widget_data(widget, now=now)
    elif bot_secret:
        from app.services.bot_login import identity_for

        identity = await identity_for(db, bot_secret, now=now)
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
                await _assign_invitation_role(db, invitation, user, now)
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
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    await db.flush()
    await _assign_invitation_role(db, invitation, user, now)
    invitation.used_at = now
    invitation.used_by_user_id = user.id
    pending.completed_at = now
    raw_session = await create_session(db, user, ip=ip, user_agent=user_agent, now=now)
    await db.commit()
    return user, raw_session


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
