from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import (
    INVITE_TYPE_CLEANING_RESPONSIBLE,
    INVITE_TYPE_EMPLOYEE,
    INVITE_TYPE_EXECUTOR,
    INVITE_TYPES,
    MSG_CONFLICT,
    MSG_INVITE_EXPIRED,
    MSG_LAST_ROLE,
    MSG_NAME_EXISTS,
    ROLE_CLEANING,
    ROLE_LABELS,
    SPECIAL_ROLES,
    STAFF_INVITE_PREFIX,
)
from app.core.errors import ApiError
from app.core.security import hash_token, new_token, telegram_bot_link
from app.core.timeutils import now_utc
from app.core.validation import name_key, require_length
from app.models import Notification, StaffInvitation, User, UserRole

MAX_NAME_LENGTH = 60
NAME_LENGTH_MESSAGE = "Имя: от 2 до 60 символов"


class UserDisableBlocker(Protocol):
    """Интерфейс расширения для будущих модулей (например, учёта оборудования).

    Блокер возвращает готовый текст отказа или None. Модуль уборки блокеров не
    регистрирует; проверка уже подключена к сценарию отключения сотрудника.
    """

    async def check(self, db: AsyncSession, target: User) -> str | None: ...


_DISABLE_BLOCKERS: list[UserDisableBlocker] = []


def register_disable_blocker(blocker: UserDisableBlocker) -> None:
    if blocker not in _DISABLE_BLOCKERS:
        _DISABLE_BLOCKERS.append(blocker)


def unregister_disable_blocker(blocker: UserDisableBlocker) -> None:
    if blocker in _DISABLE_BLOCKERS:
        _DISABLE_BLOCKERS.remove(blocker)


def serialize_user(user: User, roles: list[str]) -> dict:
    return {
        "id": user.id,
        "full_name": user.full_name,
        "is_enabled": user.is_enabled,
        "is_system_admin": user.is_system_admin,
        "bot_connected": user.telegram_chat_id is not None,
        "roles": [r for r in SPECIAL_ROLES if r in roles],
        "role_labels": [ROLE_LABELS[r] for r in roles if r in ROLE_LABELS],
        "version": user.version,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


async def roles_by_user(db: AsyncSession, user_ids: list[int] | None = None) -> dict[int, list[str]]:
    stmt = select(UserRole.user_id, UserRole.role)
    if user_ids is not None:
        if not user_ids:
            return {}
        stmt = stmt.where(UserRole.user_id.in_(user_ids))
    rows = (await db.execute(stmt)).all()
    result: dict[int, list[str]] = {}
    for user_id, role in rows:
        result.setdefault(user_id, []).append(role)
    return result


async def get_roles(db: AsyncSession, user_id: int) -> list[str]:
    rows = (await db.execute(select(UserRole.role).where(UserRole.user_id == user_id))).scalars().all()
    return list(rows)


async def count_role_holders(db: AsyncSession, role: str, *, active_only: bool = False) -> int:
    stmt = select(func.count()).select_from(UserRole).where(UserRole.role == role)
    if active_only:
        stmt = stmt.join(User, User.id == UserRole.user_id).where(User.is_enabled.is_(True))
    return int((await db.execute(stmt)).scalar_one())


async def list_users(db: AsyncSession) -> list[dict]:
    users = (await db.execute(select(User))).scalars().all()
    roles = await roles_by_user(db, [u.id for u in users])
    ordered = sorted(users, key=lambda u: u.full_name.casefold())
    return [serialize_user(u, sorted(roles.get(u.id, []))) for u in ordered]


async def create_staff_invitation(
    db: AsyncSession,
    actor: User,
    *,
    invite_type: str = INVITE_TYPE_EMPLOYEE,
    now: datetime | None = None,
) -> dict:
    now = now or now_utc()
    if invite_type not in INVITE_TYPES:
        raise ApiError(422, "Тип приглашения: выберите сотрудника, ответственного за уборку или исполнителя")
    actor_roles = await get_roles(db, actor.id)
    if invite_type == INVITE_TYPE_EMPLOYEE and not any(r in SPECIAL_ROLES for r in actor_roles):
        raise ApiError(403, "Приглашать сотрудников может обладатель особой роли.")
    if invite_type != INVITE_TYPE_EMPLOYEE and ROLE_CLEANING not in actor_roles:
        raise ApiError(403, "Ссылку этого типа может создать только ответственный за уборку.")
    if invite_type == INVITE_TYPE_EXECUTOR:
        from app.services.executors import create_executor_invitation

        return await create_executor_invitation(db, actor.id, now=now)
    if not settings.telegram_bot_username.strip():
        raise ApiError(503, "Telegram-бот не настроен.")
    raw = new_token()
    invitation = StaffInvitation(
        token_hash=hash_token(raw),
        role_code=ROLE_CLEANING if invite_type == INVITE_TYPE_CLEANING_RESPONSIBLE else None,
        created_by_user_id=actor.id,
        created_at=now,
        expires_at=now + timedelta(days=settings.staff_invitation_ttl_days),
    )
    db.add(invitation)
    await db.commit()
    return {
        "url": telegram_bot_link(STAFF_INVITE_PREFIX + raw),
        "invite_type": invite_type,
        "role_code": invitation.role_code,
        "expires_at": invitation.expires_at.isoformat(),
        "ttl_days": settings.staff_invitation_ttl_days,
    }


async def check_invitation_public(db: AsyncSession, raw_token: str) -> dict:
    invitation = (
        await db.execute(
            select(StaffInvitation).where(StaffInvitation.token_hash == hash_token(raw_token))
        )
    ).scalar_one_or_none()
    now = now_utc()
    if invitation is None or invitation.used_at is not None or invitation.expires_at <= now:
        raise ApiError(410, MSG_INVITE_EXPIRED)
    return {"valid": True}


async def rename_user(
    db: AsyncSession,
    actor: User,
    target_id: int,
    full_name: str,
    expected_version: int,
) -> dict:
    target = (await db.execute(select(User).where(User.id == target_id).with_for_update())).scalar_one_or_none()
    if target is None:
        raise ApiError(404, "Человек не найден.")
    if target.id != actor.id:
        actor_roles = await get_roles(db, actor.id)
        if not any(r in SPECIAL_ROLES for r in actor_roles):
            raise ApiError(403, "Изменять чужие имена может обладатель особой роли.")
    if target.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    cleaned = require_length(full_name, "Имя", 2, MAX_NAME_LENGTH)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(select(User).where(User.name_key == key, User.id != target.id))
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, MSG_NAME_EXISTS)
    if cleaned != target.full_name:
        target.full_name = cleaned
        target.name_key = key
        # Для истории отметок имя автора хранится в снимках и не меняется.
    target.version += 1
    target.updated_at = now_utc()
    await db.commit()
    roles = await get_roles(db, target.id)
    return serialize_user(target, sorted(roles))


async def set_special_role(
    db: AsyncSession,
    actor: User,
    target_id: int,
    role: str,
    enabled: bool,
    expected_version: int,
) -> dict:
    if role not in SPECIAL_ROLES:
        raise ApiError(422, "Неизвестная роль.")
    actor_roles = await get_roles(db, actor.id)
    if role not in actor_roles:
        raise ApiError(403, "Выдавать и снимать можно только свою роль.")
    target = (await db.execute(select(User).where(User.id == target_id).with_for_update())).scalar_one_or_none()
    if target is None:
        raise ApiError(404, "Человек не найден.")
    if target.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    target_roles = await get_roles(db, target.id)
    has_role = role in target_roles
    if enabled and not has_role:
        if not target.is_enabled:
            raise ApiError(409, "Нельзя выдать особую роль отключённому человеку.")
        db.add(UserRole(user_id=target.id, role=role, created_at=now_utc()))
    elif not enabled and has_role:
        active_holders = await count_role_holders(db, role, active_only=True)
        if target.is_enabled and active_holders <= 1:
            raise ApiError(409, MSG_LAST_ROLE)
        await db.execute(delete(UserRole).where(UserRole.user_id == target.id, UserRole.role == role))
    target.version += 1
    target.updated_at = now_utc()
    await db.commit()
    updated_roles = await get_roles(db, target.id)
    return serialize_user(target, sorted(updated_roles))


async def assign_first_role_system(
    db: AsyncSession, actor: User, target_id: int, role: str, expected_version: int
) -> dict:
    """SYSTEM_ADMIN назначает первого обладателя особой роли, пока её нет ни у кого."""
    if not actor.is_system_admin:
        raise ApiError(403, "Доступно только системному администратору.")
    if role not in SPECIAL_ROLES:
        raise ApiError(422, "Неизвестная роль.")
    if await count_role_holders(db, role, active_only=True) > 0:
        raise ApiError(409, "Роль уже назначена. Изменять её может только обладатель роли.")
    target = (await db.execute(select(User).where(User.id == target_id).with_for_update())).scalar_one_or_none()
    if target is None:
        raise ApiError(404, "Человек не найден.")
    if target.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    if not target.is_enabled:
        raise ApiError(409, "Нельзя выдать особую роль отключённому человеку.")
    db.add(UserRole(user_id=target.id, role=role, created_at=now_utc()))
    target.version += 1
    target.updated_at = now_utc()
    await db.commit()
    roles = await get_roles(db, target.id)
    return serialize_user(target, sorted(roles))


async def set_user_enabled(
    db: AsyncSession,
    actor: User,
    target_id: int,
    enabled: bool,
    expected_version: int,
) -> dict:
    actor_roles = await get_roles(db, actor.id)
    if not any(r in SPECIAL_ROLES for r in actor_roles):
        raise ApiError(403, "Отключать и включать людей может обладатель особой роли.")
    target = (await db.execute(select(User).where(User.id == target_id).with_for_update())).scalar_one_or_none()
    if target is None:
        raise ApiError(404, "Человек не найден.")
    if target.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    if target.is_enabled == enabled:
        roles = await get_roles(db, target.id)
        return serialize_user(target, sorted(roles))
    if not enabled:
        target_roles = await get_roles(db, target.id)
        for role in target_roles:
            if role in SPECIAL_ROLES and await count_role_holders(db, role, active_only=True) <= 1:
                raise ApiError(409, MSG_LAST_ROLE)
        # Интерфейс проверки для будущих модулей (оборудование и т.п.).
        for blocker in _DISABLE_BLOCKERS:
            reason = await blocker.check(db, target)
            if reason:
                raise ApiError(409, reason)
        target.is_enabled = False
        from app.services.auth import revoke_all_sessions

        await revoke_all_sessions(db, target.id)
        await db.execute(
            update(Notification)
            .where(Notification.user_id == target.id, Notification.status == "pending")
            .values(status="cancelled", last_error="Получатель отключён")
        )
    else:
        target.is_enabled = True
    target.version += 1
    target.updated_at = now_utc()
    await db.commit()
    roles = await get_roles(db, target.id)
    return serialize_user(target, sorted(roles))


async def get_user_with_roles(db: AsyncSession, user_id: int) -> tuple[User, list[str]] | None:
    user = await db.get(User, user_id)
    if user is None:
        return None
    return user, sorted(await get_roles(db, user.id))
