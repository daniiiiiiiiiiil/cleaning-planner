from __future__ import annotations

import logging
from pathlib import Path
from datetime import timedelta

from aiogram.methods import GetMe
from aiogram.exceptions import TelegramConflictError
from sqlalchemy import select

from app.bot.main import (
    TELEGRAM_CONFLICT_MESSAGE,
    TelegramConflictLogFilter,
    start_polling,
)
from app.config import settings
from app.core.constants import (
    MSG_ACCESS_ONLY_STAFF,
    ROLE_CLEANING,
)
from app.db import SessionLocal
from app.core.timeutils import now_utc
from app.models import Executor, ExecutorInvitation, StaffInvitation, User, UserRole
from app.services import bot_login
from app.services.bot_actions import (
    BOT_CONNECTED_TEXT,
    BOT_CONNECT_INVALID,
    handle_bot_start,
    handle_bot_text,
)
from tests.conftest import ADMIN_TG_ID, new_client
from tests.helpers import (
    login_admin,
    register_staff,
)


def _start_payload(url: str) -> str:
    return url.split("start=", 1)[1]


async def test_bot_login_confirm_saves_chat_id_without_extra_button(client):
    started = (await client.post("/api/auth/bot-login/start")).json()
    code = started["url"].split("start=login_", 1)[1]
    async with SessionLocal() as db:
        assert await bot_login.confirm(
            db, code, ADMIN_TG_ID, "admin", telegram_chat_id=777123
        )
    async with SessionLocal() as db:
        admin = (
            await db.execute(select(User).where(User.telegram_user_id == ADMIN_TG_ID))
        ).scalar_one()
        assert admin.telegram_chat_id == 777123
        assert admin.bot_connected_at is not None
    r = await client.post("/api/auth/telegram", json={"bot_secret": started["secret"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "authenticated"
    info = (await client.get("/api/auth/me")).json()
    assert info["bot_connected"] is True


async def test_connect_bot_plain_link_and_repeated_start_is_idempotent(client):
    await login_admin(client)
    r = await client.get("/api/auth/connect-bot", follow_redirects=False)
    assert r.status_code == 302, r.text
    url = r.headers["location"]
    assert url.startswith("https://t.me/office_test_bot?start=connect_")
    payload = _start_payload(url)

    async with SessionLocal() as db:
        reply = await handle_bot_start(db, payload, ADMIN_TG_ID, 777124)
    assert reply == BOT_CONNECTED_TEXT
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, payload, ADMIN_TG_ID, 777124)
    assert reply == BOT_CONNECTED_TEXT
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, "", ADMIN_TG_ID, 777124)
    assert reply == BOT_CONNECTED_TEXT
    async with SessionLocal() as db:
        assert await handle_bot_start(db, payload, 999999, 999999) == BOT_CONNECT_INVALID
    info = (await client.get("/api/auth/me")).json()
    assert info["bot_connected"] is True


async def test_telegram_conflict_logs_clear_message(caplog):
    class ConflictDispatcher:
        async def start_polling(self, *args, **kwargs):
            raise TelegramConflictError(method=GetMe(), message="Conflict")

    with caplog.at_level(logging.ERROR, logger="app.bot"):
        await start_polling(ConflictDispatcher(), object())
    assert TELEGRAM_CONFLICT_MESSAGE in caplog.text
    assert "уже запущен в другом месте" in caplog.text


async def test_staff_registration_via_bot_sets_role_chat_and_site(client):
    await login_admin(client)
    r = await client.post(
        "/api/users/invitations", json={"invite_type": "cleaning_responsible"}
    )
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith("https://t.me/office_test_bot?start=invite_")
    payload = _start_payload(url)
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, payload, 8101, 8101, "newbie")
        assert "Введите имя" in reply
        # Повторный Start тем же человеком до ввода имени не теряет приглашение.
        assert "Введите имя" in await handle_bot_start(db, payload, 8101, 8101, "newbie")
        reply = await handle_bot_text(db, 8101, "  Новый Ответственный  ")
    assert "зарегистрированы" in reply
    assert settings.public_base_url.rstrip("/") in reply
    async with SessionLocal() as db:
        user = (
            await db.execute(select(User).where(User.telegram_user_id == 8101))
        ).scalar_one()
        assert user.full_name == "Новый Ответственный"
        assert user.is_enabled is True
        assert user.telegram_chat_id == 8101 and user.bot_connected_at is not None
        role_rows = (
            await db.execute(select(UserRole.role).where(UserRole.user_id == user.id))
        ).scalars().all()
        assert role_rows == [ROLE_CLEANING]
        invitation = (await db.execute(select(StaffInvitation))).scalar_one()
        assert invitation.used_at is not None
        assert invitation.used_by_user_id == user.id


async def test_existing_registered_user_is_not_duplicated_and_gets_role(client):
    await login_admin(client)
    async with new_client() as emp_client:
        employee = await register_staff(
            emp_client, 8201, "Уже Работает", inviter=client
        )
    r = await client.post(
        "/api/users/invitations", json={"invite_type": "cleaning_responsible"}
    )
    payload = _start_payload(r.json()["url"])
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, payload, 8201, 8201, "already")
    assert "уже зарегистрированы" in reply
    async with SessionLocal() as db:
        same = (
            await db.execute(select(User).where(User.telegram_user_id == 8201))
        ).scalar_one()
        assert same.id == employee["id"]
        users = (await db.execute(select(User))).scalars().all()
        assert len(users) == 2  # администратор + этот человек
        roles = (
            await db.execute(select(UserRole.role).where(UserRole.user_id == same.id))
        ).scalars().all()
        assert ROLE_CLEANING in roles
    # Ссылка уже использована; второму Telegram она не достанется.
    async with SessionLocal() as db:
        from app.core.constants import MSG_INVITE_EXPIRED

        assert await handle_bot_start(db, payload, 8202, 8202) == MSG_INVITE_EXPIRED


async def test_disabled_existing_user_is_not_enabled_by_invitation(client):
    await login_admin(client)
    async with new_client() as emp_client:
        employee = await register_staff(
            emp_client, 8203, "Отключённый Сотрудник", inviter=client
        )
    r = await client.get("/api/users")
    row = next(u for u in r.json()["users"] if u["id"] == employee["id"])
    r = await client.patch(
        f"/api/users/{employee['id']}/enabled",
        json={"enabled": False, "version": row["version"]},
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        "/api/users/invitations", json={"invite_type": "cleaning_responsible"}
    )
    payload = _start_payload(r.json()["url"])
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, payload, 8203, 8203)
    assert reply == MSG_ACCESS_ONLY_STAFF
    async with SessionLocal() as db:
        same = (
            await db.execute(select(User).where(User.telegram_user_id == 8203))
        ).scalar_one()
        assert same.is_enabled is False
        assert len((await db.execute(select(User))).scalars().all()) == 2


async def test_staff_start_can_retry_and_take_over_unfinished_invitation(client):
    await login_admin(client)
    r = await client.post("/api/users/invitations", json={"invite_type": "employee"})
    payload = _start_payload(r.json()["url"])

    async with SessionLocal() as db:
        assert "Введите имя" in await handle_bot_start(db, payload, 8301, 8301)
        # Повторный Start /start тем же Telegram не должен говорить «не действует».
        assert "Введите имя" in await handle_bot_start(db, payload, 8301, 8301)
        # Пока имя не введено, ссылку можно переоткрыть с другого Telegram.
        assert "Введите имя" in await handle_bot_start(db, payload, 8302, 8302)
        # Старый Telegram после этого уже не завершает заявку.
        assert await handle_bot_text(db, 8301, "Старый Открыватель") is None
        reply = await handle_bot_text(db, 8302, "Новый Сотрудник")
    assert "зарегистрированы" in reply
    async with SessionLocal() as db:
        users = (
            await db.execute(select(User).where(User.telegram_user_id.in_([8301, 8302])))
        ).scalars().all()
        assert len(users) == 1
        assert users[0].telegram_user_id == 8302
        assert users[0].telegram_chat_id == 8302
    async with SessionLocal() as db:
        from app.core.constants import MSG_INVITE_EXPIRED

        assert await handle_bot_start(db, payload, 8302, 8302) == MSG_INVITE_EXPIRED


async def test_executor_start_can_retry_take_over_and_expiry_is_checked_on_name(
    client,
):
    await login_admin(client)
    r = await client.post("/api/executors/invitations")
    raw = r.json()["url"].split("start=exec_", 1)[1]
    async with SessionLocal() as db:
        assert "Введите имя" in await handle_bot_start(db, f"exec_{raw}", 8401, 8401)
        # Раньше второй Start до ввода имени уже отвечал «Приглашение не действует».
        assert "Введите имя" in await handle_bot_start(db, f"exec_{raw}", 8401, 8401)
        # Незавершённое приглашение можно переоткрыть с другого Telegram.
        assert "Введите имя" in await handle_bot_start(db, f"exec_{raw}", 8402, 8402)
        assert await handle_bot_text(db, 8401, "Старый Исполнитель") is None
        reply = await handle_bot_text(db, 8402, "Новый Исполнитель")
    assert "Имя сохранено" in reply
    async with SessionLocal() as db:
        executors = (
            await db.execute(
                select(Executor).where(Executor.telegram_user_id.in_([8401, 8402]))
            )
        ).scalars().all()
        assert len(executors) == 1
        assert executors[0].telegram_user_id == 8402
        invitation = (await db.execute(select(ExecutorInvitation))).scalar_one()
        assert invitation.completed_at is not None
    async with SessionLocal() as db:
        from app.core.constants import MSG_INVITE_EXPIRED

        assert await handle_bot_start(db, f"exec_{raw}", 8402, 8402) == MSG_INVITE_EXPIRED

    # Просроченная ссылка не должна регистрировать исполнителя даже если Start
    # был нажат до истечения срока, а имя ввели уже после.
    r = await client.post("/api/executors/invitations")
    raw_late = r.json()["url"].split("start=exec_", 1)[1]
    started_at = now_utc()
    async with SessionLocal() as db:
        await handle_bot_start(db, f"exec_{raw_late}", 8403, 8403, now=started_at)
    async with SessionLocal() as db:
        from app.core.constants import MSG_INVITE_EXPIRED

        reply = await handle_bot_text(
            db, 8403, "Поздний Исполнитель", now=started_at + timedelta(days=8)
        )
    assert reply == MSG_INVITE_EXPIRED
    async with SessionLocal() as db:
        assert (
            await db.execute(select(Executor).where(Executor.telegram_user_id == 8403))
        ).scalar_one_or_none() is None


def test_aiogram_conflict_filter_writes_clear_message(caplog):
    record = logging.LogRecord(
        "aiogram.dispatcher",
        logging.ERROR,
        __file__,
        1,
        "Failed to fetch updates - %s: %s",
        ("TelegramConflictError", "Conflict: terminated by other getUpdates request"),
        None,
    )
    with caplog.at_level(logging.ERROR, logger="app.bot"):
        assert TelegramConflictLogFilter().filter(record) is True
    assert TELEGRAM_CONFLICT_MESSAGE in caplog.text
    assert "уже запущен в другом месте" in caplog.text


def test_ui_contract_profile_refreshes_and_connect_bot_is_plain_link():
    root = Path(__file__).resolve().parents[2] / "frontend" / "src"
    queries = (root / "lib" / "queries.ts").read_text(encoding="utf-8")
    profile = (root / "pages" / "ProfilePage.tsx").read_text(encoding="utf-8")
    auth_button = (root / "components" / "TelegramAuthButton.tsx").read_text(encoding="utf-8")
    assert "LIVE_INTERVAL = 5000" in queries
    assert "query.state.data ? LIVE_INTERVAL : false" in queries
    assert 'href="/api/auth/connect-bot"' in profile
    assert "window.open" not in profile
    # Опрос подтверждения не зависит от нестабильной ссылки onAuth/рендеров /me.
    assert "bot-login-status" in auth_button
    assert "refetchInterval" in auth_button
