from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import CompleteIn, ItemUpdateIn
from app.config import settings
from app.db import get_db
from app.services.auth import assert_staff_invitation_valid
from app.services.cleanings import (
    complete_via_link,
    get_executor_link_view,
    update_item_via_link,
)
from app.services.diagnostics import collect_full_health

router = APIRouter(prefix="/api", tags=["public"])


@router.get("/health")
async def health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}


@router.get("/health/full")
async def health_full(response: Response, db: AsyncSession = Depends(get_db)):
    """Расширенная диагностика: Telegram (через прокси), Google, календарь, outbox."""
    response.headers["Cache-Control"] = "no-store"
    return await collect_full_health(db)


@router.get("/config/public")
async def public_config():
    return {
        "app_name": "Офис-бот",
        "telegram_bot_username": settings.telegram_bot_username.strip().lstrip("@"),
        "telegram_bot_id": settings.telegram_bot_id,
        "telegram_login_enabled": bool(
            settings.telegram_bot_username.strip() and settings.telegram_bot_token.strip()
        ),
        "telegram_login_ttl_seconds": settings.telegram_login_ttl_seconds,
        "telegram_login_poll_interval_ms": settings.telegram_login_poll_interval_ms,
        "company_timezone": settings.company_timezone,
        "telegram_auth_max_age_seconds": settings.telegram_auth_max_age_seconds,
    }


@router.get("/public/invitations/{token}")
async def invitation_status(token: str, db: AsyncSession = Depends(get_db)):
    await assert_staff_invitation_valid(db, token)
    return {"valid": True}


@router.get("/public/executor-link/{token}")
async def executor_link_view(token: str, response: Response, db: AsyncSession = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return await get_executor_link_view(db, token)


@router.patch("/public/executor-link/{token}/items/{item_id}")
async def executor_link_update_item(
    token: str,
    item_id: int,
    payload: ItemUpdateIn,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    return await update_item_via_link(
        db,
        token,
        item_id,
        expected_version=payload.version,
        checked=payload.checked,
        comment_provided="comment" in payload.model_fields_set,
        comment=payload.comment,
    )


@router.post("/public/executor-link/{token}/complete")
async def executor_link_complete(
    token: str,
    payload: CompleteIn,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    return await complete_via_link(db, token, expected_version=payload.version)
