from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.cookies import clear_session_cookie, client_ip, set_session_cookie
from app.api.deps import AuthContext, get_auth, request_raw_session
from app.api.schemas import CompleteRegistrationIn, TelegramAuthIn, TelegramLoginLinkIn
from app.config import settings
from app.core.constants import ROLE_LABELS
from app.db import get_db
from app.models import User
from app.services.auth import (
    cancel_telegram_login_request,
    complete_registration,
    create_bot_connect_link,
    create_session,
    create_telegram_login_request,
    poll_telegram_login,
    revoke_session_by_token,
    start_telegram_auth,
    user_public,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login-link")
async def telegram_login_link_create(
    request: Request,
    response: Response,
    payload: TelegramLoginLinkIn | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Основной вход: одноразовая ссылка в бота. Не зависит от Telegram Login Widget."""
    response.headers["Cache-Control"] = "no-store"
    return await create_telegram_login_request(
        db,
        invite_token=payload.invite_token if payload else None,
        ip=client_ip(request),
    )


@router.get("/login-link/{token}")
async def telegram_login_link_poll(
    token: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    result = await poll_telegram_login(
        db,
        token,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    if result.get("status") == "authenticated":
        raw_session = result.pop("session_token")
        user = await db.get(User, result["user_id"])
        if user is None or not user.is_enabled:
            from app.core.constants import MSG_ACCESS_ONLY_STAFF
            from app.core.errors import ApiError

            raise ApiError(403, MSG_ACCESS_ONLY_STAFF)
        set_session_cookie(response, raw_session)
        return {"status": "authenticated", "user": await user_public(db, user)}
    return result


@router.post("/login-link/{token}/cancel")
async def telegram_login_link_cancel(
    token: str, response: Response, db: AsyncSession = Depends(get_db)
):
    response.headers["Cache-Control"] = "no-store"
    await cancel_telegram_login_request(db, token)
    return {"ok": True}


@router.post("/telegram")
async def telegram_auth(
    payload: TelegramAuthIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    result = await start_telegram_auth(
        db,
        init_data=payload.init_data,
        widget=payload.widget,
        invite_token=payload.invite_token,
    )
    if result["status"] == "registration_required":
        return result
    user = await db.get(User, result["user_id"])
    if user is None or not user.is_enabled:
        from app.core.constants import MSG_ACCESS_ONLY_STAFF
        from app.core.errors import ApiError

        raise ApiError(403, MSG_ACCESS_ONLY_STAFF)
    raw = await create_session(
        db,
        user,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    await db.commit()
    set_session_cookie(response, raw)
    return {"status": "authenticated", "user": await user_public(db, user)}


@router.post("/register")
async def register(
    payload: CompleteRegistrationIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    user, raw = await complete_registration(
        db,
        registration_token=payload.registration_token,
        full_name=payload.full_name,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    set_session_cookie(response, raw)
    return {"status": "authenticated", "user": await user_public(db, user)}


@router.post("/logout")
async def logout(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    raw = request_raw_session(request)
    await revoke_session_by_token(db, raw)
    await db.commit()
    clear_session_cookie(response)
    return {"ok": True}


@router.get("/me")
async def me(ctx: AuthContext = Depends(get_auth), db: AsyncSession = Depends(get_db)):
    data = await user_public(db, ctx.user)
    data["roles"] = sorted(ctx.roles)
    data["role_labels"] = [ROLE_LABELS[code] for code in ctx.roles if code in ROLE_LABELS]
    data["is_cleaning_responsible"] = ctx.is_cleaning_responsible
    data["has_any_special"] = ctx.has_any_special
    return data


@router.post("/connect-bot")
async def connect_bot(ctx: AuthContext = Depends(get_auth), db: AsyncSession = Depends(get_db)):
    url = await create_bot_connect_link(db, ctx.user)
    return {"url": url, "telegram_bot_username": settings.telegram_bot_username}
