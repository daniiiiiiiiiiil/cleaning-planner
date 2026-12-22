from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.config import settings
from app.core.constants import (
    MSG_ACCESS_ONLY_STAFF,
    MSG_INVITE_EXPIRED,
    MSG_LOGIN_CONFIRMED,
    MSG_LOGIN_LINK_CANCELLED,
    MSG_LOGIN_LINK_EXPIRED,
    MSG_LOGIN_LINK_INVALID,
    MSG_LOGIN_LINK_USED,
)
from app.core.security import hash_token
from app.db import SessionLocal
from app.models import TelegramLoginRequest, User
from app.services.bot_actions import handle_bot_start
from tests.conftest import ADMIN_TG_ID, new_client
from tests.helpers import me


async def _confirm(token: str, telegram_id: int, chat_id: int | None = None, username: str | None = None) -> str:
    async with SessionLocal() as db:
        return await handle_bot_start(
            db,
            f"login_{token}",
            telegram_id,
            chat_id if chat_id is not None else telegram_id,
            telegram_username=username,
        )


async def _login_request(token: str) -> TelegramLoginRequest | None:
    async with SessionLocal() as db:
        return (
            await db.execute(
                select(TelegramLoginRequest).where(
                    TelegramLoginRequest.token_hash == hash_token(token)
                )
            )
        ).scalar_one_or_none()


async def test_deeplink_login_unknown_user_without_invite_is_denied(client):
    r = await client.post("/api/auth/login-link", json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "pending"
    assert data["url"] == f"https://t.me/office_test_bot?start=login_{data['token']}"
    assert data["tg_url"] == f"tg://resolve?domain=office_test_bot&start=login_{data['token']}"
    assert data["expires_in_seconds"] == settings.telegram_login_ttl_seconds == 600
    assert data["poll_interval_ms"] == settings.telegram_login_poll_interval_ms
    token = data["token"]

    pending = await client.get(f"/api/auth/login-link/{token}")
    assert pending.status_code == 200
    assert pending.json()["status"] == "pending"

    request = await _login_request(token)
    assert request is not None
    assert request.token_hash == hash_token(token)
    assert request.token_hash != token  # в БД только хеш
    assert request.status == "pending"
    assert request.telegram_user_id is None and request.telegram_chat_id is None

    reply = await _confirm(token, 777001, 777001, "guest")
    assert reply == MSG_LOGIN_CONFIRMED
    request = await _login_request(token)
    assert request is not None
    assert request.status == "confirmed"
    assert request.telegram_user_id == 777001
    assert request.telegram_chat_id == 777001
    assert request.telegram_username == "guest"

    # Пользователя нет в списке и приглашения нет → только точный отказ, без сессии
    denied = await client.get(f"/api/auth/login-link/{token}")
    assert denied.status_code == 403
    assert denied.json()["detail"] == MSG_ACCESS_ONLY_STAFF
    assert settings.session_cookie_name not in client.cookies
    request = await _login_request(token)
    assert request is not None and request.status == "denied"


async def test_deeplink_login_existing_user_binds_chat_session_and_is_one_time(client):
    r = await client.post("/api/auth/login-link", json={})
    token = r.json()["token"]

    reply = await _confirm(token, ADMIN_TG_ID, ADMIN_TG_ID, "admin_from_link")
    assert reply == MSG_LOGIN_CONFIRMED
    # Повторное подтверждение не перезаписывает Telegram ID/Chat ID
    assert await _confirm(token, 999999, 999999, "intruder") == MSG_LOGIN_LINK_USED

    request = await _login_request(token)
    assert request is not None
    assert request.status == "confirmed"
    assert request.telegram_user_id == ADMIN_TG_ID
    assert request.telegram_chat_id == ADMIN_TG_ID

    response = await client.get(f"/api/auth/login-link/{token}")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "authenticated"
    assert data["user"]["full_name"] == "Администратор Офиса"
    assert settings.session_cookie_name in client.cookies

    request = await _login_request(token)
    assert request is not None and request.status == "consumed"
    assert request.consumed_at is not None and request.user_id == data["user"]["id"]

    async with SessionLocal() as db:
        user = await db.get(User, data["user"]["id"])
        assert user is not None
        assert user.telegram_chat_id == ADMIN_TG_ID
        assert user.bot_connected_at is not None
        assert user.telegram_username == "admin_from_link"

    info = await me(client)
    assert info["bot_connected"] is True

    # Одноразовость: другой клиент уже не получит сессию по этой ссылке
    async with new_client() as other:
        again = await other.get(f"/api/auth/login-link/{token}")
        assert again.status_code == 410
        assert again.json()["detail"] == MSG_LOGIN_LINK_USED
        assert settings.session_cookie_name not in other.cookies

    # Отзыв сессии: после выхода старая сессия недействительна, ссылка не переиспользуется
    logout = await client.post("/api/auth/logout")
    assert logout.status_code == 200
    assert (await client.get("/api/auth/me")).status_code == 401
    async with new_client() as other:
        again = await other.get(f"/api/auth/login-link/{token}")
        assert again.status_code == 410
        assert again.json()["detail"] == MSG_LOGIN_LINK_USED


async def test_deeplink_login_ttl_and_expired_link(client):
    created = (await client.post("/api/auth/login-link", json={})).json()
    token = created["token"]
    expires = datetime.fromisoformat(created["expires_at"])
    delta = expires - datetime.now(timezone.utc)
    assert timedelta(seconds=settings.telegram_login_ttl_seconds - 5) <= delta <= timedelta(
        seconds=settings.telegram_login_ttl_seconds + 5
    )

    async with SessionLocal() as db:
        await db.execute(
            update(TelegramLoginRequest)
            .where(TelegramLoginRequest.token_hash == hash_token(token))
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        await db.commit()

    r = await client.get(f"/api/auth/login-link/{token}")
    assert r.status_code == 410
    assert r.json()["detail"] == MSG_LOGIN_LINK_EXPIRED
    request = await _login_request(token)
    assert request is not None and request.status == "expired"
    # После истечения бот тоже уже не может подтвердить ссылку
    assert await _confirm(token, ADMIN_TG_ID) == MSG_LOGIN_LINK_EXPIRED

    # Ссылка подтверждена ботом, но сайт не успел опросить до истечения TTL
    second = (await client.post("/api/auth/login-link", json={})).json()
    token2 = second["token"]
    assert await _confirm(token2, ADMIN_TG_ID) == MSG_LOGIN_CONFIRMED
    async with SessionLocal() as db:
        await db.execute(
            update(TelegramLoginRequest)
            .where(TelegramLoginRequest.token_hash == hash_token(token2))
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        await db.commit()
    r = await client.get(f"/api/auth/login-link/{token2}")
    assert r.status_code == 410
    assert r.json()["detail"] == MSG_LOGIN_LINK_EXPIRED
    assert settings.session_cookie_name not in client.cookies


async def test_deeplink_login_cancel_invalid_and_disabled_user(client):
    # Отмена пользователем до подтверждения
    created = (await client.post("/api/auth/login-link", json={})).json()
    token = created["token"]
    cancelled = await client.post(f"/api/auth/login-link/{token}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["ok"] is True
    r = await client.get(f"/api/auth/login-link/{token}")
    assert r.status_code == 410
    assert r.json()["detail"] == MSG_LOGIN_LINK_CANCELLED
    assert await _confirm(token, ADMIN_TG_ID) == MSG_LOGIN_LINK_CANCELLED

    # Неизвестный токен
    r = await client.get("/api/auth/login-link/unknown-token-123456789")
    assert r.status_code == 410
    assert r.json()["detail"] == MSG_LOGIN_LINK_INVALID

    # Бот подтвердил, но сотрудника успели отключить до получения сессии
    second = (await client.post("/api/auth/login-link", json={})).json()
    token2 = second["token"]
    assert await _confirm(token2, ADMIN_TG_ID) == MSG_LOGIN_CONFIRMED
    async with SessionLocal() as db:
        await db.execute(
            update(User).where(User.telegram_user_id == ADMIN_TG_ID).values(is_enabled=False)
        )
        await db.commit()
    r = await client.get(f"/api/auth/login-link/{token2}")
    assert r.status_code == 403
    assert r.json()["detail"] == MSG_ACCESS_ONLY_STAFF
    assert settings.session_cookie_name not in client.cookies
    request = await _login_request(token2)
    assert request is not None and request.status == "denied"


async def test_deeplink_login_new_staff_with_invitation_and_chat_binding(client):
    # Администратор входит уже новым deep-link способом (без Telegram Login Widget)
    admin_link = (await client.post("/api/auth/login-link", json={})).json()["token"]
    assert await _confirm(admin_link, ADMIN_TG_ID, ADMIN_TG_ID, "admin") == MSG_LOGIN_CONFIRMED
    r = await client.get(f"/api/auth/login-link/{admin_link}")
    assert r.status_code == 200 and r.json()["status"] == "authenticated"
    assert (await me(client))["full_name"] == "Администратор Офиса"

    invite = await client.post("/api/users/invitations")
    assert invite.status_code == 200
    invite_token = invite.json()["url"].rsplit("/", 1)[-1]

    async with new_client() as employee:
        created = await employee.post("/api/auth/login-link", json={"invite_token": invite_token})
        assert created.status_code == 200, created.text
        token = created.json()["token"]
        assert await _confirm(token, 880001, 880001, "new_employee") == MSG_LOGIN_CONFIRMED

        poll = await employee.get(f"/api/auth/login-link/{token}")
        assert poll.status_code == 200, poll.text
        body = poll.json()
        assert body["status"] == "registration_required"
        registration_token = body["registration_token"]
        assert settings.session_cookie_name not in employee.cookies

        # Повторный опрос уже использованной ссылки входа невозможен
        repeat = await employee.get(f"/api/auth/login-link/{token}")
        assert repeat.status_code == 410
        assert repeat.json()["detail"] == MSG_LOGIN_LINK_USED

        registered = await employee.post(
            "/api/auth/register",
            json={"registration_token": registration_token, "full_name": "Новый Сотрудник"},
        )
        assert registered.status_code == 200, registered.text
        user = registered.json()["user"]
        assert user["roles"] == []
        assert user["bot_connected"] is True

        info = await me(employee)
        assert info["full_name"] == "Новый Сотрудник"
        assert info["bot_connected"] is True

        async with SessionLocal() as db:
            db_user = await db.get(User, user["id"])
            assert db_user is not None
            assert db_user.telegram_user_id == 880001
            assert db_user.telegram_chat_id == 880001  # привязан из deep-link заявки
            assert db_user.bot_connected_at is not None

        # Приглашение израсходовано
        status = await employee.get(f"/api/public/invitations/{invite_token}")
        assert status.status_code == 410
        assert status.json()["detail"] == MSG_INVITE_EXPIRED

        # По недействительному приглашению новую ссылку входа не создать
        bad = await employee.post("/api/auth/login-link", json={"invite_token": "used-or-unknown-invite"})
        assert bad.status_code == 410
        assert bad.json()["detail"] == MSG_INVITE_EXPIRED
