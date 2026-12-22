from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import executor_link, hash_token, new_token
from app.core.timeutils import now_utc
from app.models import ExecutorAccessLink


async def issue_link(db: AsyncSession, cleaning_id: int, executor_id: int, now: datetime | None = None) -> str:
    """Создаёт новую персональную ссылку; в БД пишется только SHA-256 токена."""
    now = now or now_utc()
    raw = new_token()
    db.add(
        ExecutorAccessLink(
            cleaning_id=cleaning_id,
            executor_id=executor_id,
            token_hash=hash_token(raw),
            created_at=now,
        )
    )
    await db.flush()
    return executor_link(raw)


async def revoke_links_for_cleaning(
    db: AsyncSession, cleaning_id: int, *, executor_id: int | None = None, now: datetime | None = None
) -> None:
    stmt = update(ExecutorAccessLink).where(
        ExecutorAccessLink.cleaning_id == cleaning_id, ExecutorAccessLink.revoked_at.is_(None)
    )
    if executor_id is not None:
        stmt = stmt.where(ExecutorAccessLink.executor_id == executor_id)
    await db.execute(stmt.values(revoked_at=now or now_utc()))


async def revoke_links_for_executor(
    db: AsyncSession, executor_id: int, *, now: datetime | None = None
) -> None:
    await db.execute(
        update(ExecutorAccessLink)
        .where(ExecutorAccessLink.executor_id == executor_id, ExecutorAccessLink.revoked_at.is_(None))
        .values(revoked_at=now or now_utc())
    )


async def find_link_by_token(db: AsyncSession, raw_token: str) -> ExecutorAccessLink | None:
    return (
        await db.execute(
            select(ExecutorAccessLink).where(ExecutorAccessLink.token_hash == hash_token(raw_token or ""))
        )
    ).scalar_one_or_none()
