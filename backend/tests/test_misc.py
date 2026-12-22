from __future__ import annotations

from sqlalchemy import func, select

from app.bootstrap import bootstrap
from app.config import settings
from app.db import SessionLocal
from app.models import User, UserRole


async def test_bootstrap_is_idempotent():
    async with SessionLocal() as db:
        await bootstrap(db)
        await bootstrap(db)
        users = int((await db.execute(select(func.count()).select_from(User))).scalar_one())
        roles = int((await db.execute(select(func.count()).select_from(UserRole))).scalar_one())
        assert users == 1
        assert roles == 1  # только первая роль «Ответственный за уборку»


async def test_rate_limit_returns_429(client):
    old_enabled = settings.rate_limit_enabled
    old_limit = settings.rate_limit_requests_per_minute
    settings.rate_limit_enabled = True
    settings.rate_limit_requests_per_minute = 2
    try:
        r1 = await client.get("/api/config/public")
        r2 = await client.get("/api/config/public")
        r3 = await client.get("/api/config/public")
        assert r1.status_code == 200 and r2.status_code == 200
        assert r3.status_code == 429
        assert r3.json()["detail"] == "Слишком много запросов. Попробуйте позже."
        assert r3.headers.get("retry-after") == "60"
    finally:
        settings.rate_limit_enabled = old_enabled
        settings.rate_limit_requests_per_minute = old_limit
