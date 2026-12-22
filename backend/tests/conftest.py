from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, time, timedelta, timezone

if sys.platform == "win32":
    # psycopg AsyncConnection не поддерживает ProactorEventLoop на Windows (в Docker Linux ограничения нет).
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# Тесты разрушают схему БД. Всегда используем отдельную тестовую базу
# (TEST_DATABASE_URL), а не DATABASE_URL из рабочего .env.
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://office:office@127.0.0.1:55432/office_test",
)
os.environ["TELEGRAM_BOT_TOKEN"] = "123456:TEST_TOKEN"
os.environ["TELEGRAM_BOT_USERNAME"] = "office_test_bot"
os.environ["PUBLIC_BASE_URL"] = "https://testserver"
os.environ["SESSION_COOKIE_SECURE"] = "false"
os.environ["INITIAL_ADMIN_TELEGRAM_ID"] = "1000001"
os.environ["INITIAL_ADMIN_FULL_NAME"] = "Администратор Офиса"
os.environ["INITIAL_ADMIN_ENABLED"] = "true"
os.environ["INITIAL_ADMIN_IS_SYSTEM_ADMIN"] = "true"
os.environ["INITIAL_ADMIN_GRANT_CLEANING_RESPONSIBLE"] = "true"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["COMPANY_TIMEZONE"] = "Europe/Moscow"
os.environ["LOG_DIR"] = "logs_test"
# Не наследовать реальные прокси/Google-настройки из рабочего .env.
for _key in ("TELEGRAM_PROXY", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
    os.environ[_key] = ""
os.environ["GOOGLE_CALENDAR_ID"] = ""
os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"] = ""
os.environ["TELEGRAM_LOGIN_TTL_SECONDS"] = "600"
os.environ["TELEGRAM_HEALTH_TIMEOUT_SECONDS"] = "3"

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text

from app.bootstrap import bootstrap
from app.db import SessionLocal, engine
from app.main import app
from app.models import Base
from app.core.timeutils import company_tz, local_today

ADMIN_TG_ID = 1000001
ADMIN_NAME = "Администратор Офиса"


async def _truncate_all() -> None:
    async with engine.begin() as conn:
        names = ", ".join(f'"{t.name}"' for t in reversed(Base.metadata.sorted_tables))
        await conn.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _schema():
    db_name = engine.url.database or ""
    if not db_name.endswith("_test"):
        raise RuntimeError(
            "Тесты можно запускать только против базы с именем, оканчивающимся на _test; "
            f"сейчас выбрана {db_name!r}."
        )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def reset_db(_schema):
    await _truncate_all()
    async with SessionLocal() as db:
        await bootstrap(db)
    yield


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://testserver")


@pytest_asyncio.fixture
async def client():
    async with new_client() as c:
        yield c


def at_local(day, hour: int = 12, minute: int = 0) -> datetime:
    """Осознанный момент времени в часовом поясе компании, выраженный в UTC."""
    return datetime.combine(day, time(hour, minute), tzinfo=company_tz()).astimezone(timezone.utc)


def today():
    return local_today()


def future(days: int):
    return local_today() + timedelta(days=days)
