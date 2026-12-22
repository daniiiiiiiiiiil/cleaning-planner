from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import ROLE_CLEANING, SPECIAL_ROLES
from app.core.errors import ApiError
from app.db import get_db
from app.models import User
from app.services.auth import resolve_session
from app.services.users import get_roles


@dataclass(slots=True)
class AuthContext:
    user: User
    roles: list[str]

    @property
    def is_cleaning_responsible(self) -> bool:
        return ROLE_CLEANING in self.roles

    @property
    def has_any_special(self) -> bool:
        return any(r in SPECIAL_ROLES for r in self.roles)


def request_raw_session(request: Request) -> str | None:
    raw = request.cookies.get(settings.session_cookie_name)
    if raw:
        return raw
    authorization = request.headers.get("authorization") or ""
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None


async def get_current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    raw = request_raw_session(request)
    resolved = await resolve_session(db, raw)
    if resolved is None:
        raise ApiError(401, "Требуется вход через Telegram.")
    user, _session = resolved
    await db.commit()
    request.state.refreshed_session_token = raw
    return user


async def get_auth(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AuthContext:
    roles = sorted(await get_roles(db, user.id))
    return AuthContext(user=user, roles=roles)


async def require_cleaning_responsible(ctx: AuthContext = Depends(get_auth)) -> AuthContext:
    if ROLE_CLEANING not in ctx.roles:
        raise ApiError(403, "Доступно только ответственному за уборку.")
    return ctx


async def require_any_special(ctx: AuthContext = Depends(get_auth)) -> AuthContext:
    if not ctx.has_any_special:
        raise ApiError(403, "Доступно только обладателю особой роли.")
    return ctx


async def require_people_access(ctx: AuthContext = Depends(get_auth)) -> AuthContext:
    if not (ctx.has_any_special or ctx.user.is_system_admin):
        raise ApiError(403, "Доступно только обладателю особой роли.")
    return ctx


async def require_system_admin(ctx: AuthContext = Depends(get_auth)) -> AuthContext:
    if not ctx.user.is_system_admin:
        raise ApiError(403, "Доступно только системному администратору.")
    return ctx
