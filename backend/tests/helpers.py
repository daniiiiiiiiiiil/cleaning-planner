from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from urllib.parse import parse_qs, urlparse

from app.config import settings

TOKEN = "123456:TEST_TOKEN"
ADMIN_TG_ID = 1000001


def make_widget(
    telegram_id: int,
    first_name: str = "Тест",
    username: str | None = None,
    *,
    unique: bool = True,
    auth_date: int | None = None,
) -> dict:
    """Корректно подписанные данные Telegram Login Widget для тестов."""
    data = {
        "id": str(telegram_id),
        "first_name": first_name,
        "username": username or f"user{telegram_id}",
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
    }
    if unique:
        data["photo_url"] = f"https://example.test/{uuid.uuid4().hex}.jpg"
    pairs = sorted(data.items())
    check_string = "\n".join(f"{k}={v}" for k, v in pairs)
    secret_key = hashlib.sha256(settings.telegram_bot_token.encode("utf-8")).digest()
    data["hash"] = hmac.new(secret_key, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    return data


async def login_existing(client, telegram_id: int, username: str | None = None) -> dict:
    response = await client.post(
        "/api/auth/telegram",
        json={"widget": make_widget(telegram_id, username=username)},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def login_admin(client) -> dict:
    data = await login_existing(client, ADMIN_TG_ID, "admin")
    assert data["status"] == "authenticated"
    return data["user"]


async def invite_payload(client) -> str:
    response = await client.post("/api/users/invitations")
    assert response.status_code == 200, response.text
    url = response.json()["url"]
    assert url.startswith("https://t.me/"), url
    payload = parse_qs(urlparse(url).query).get("start", [""])[0]
    assert payload.startswith("invite_"), payload
    return payload


async def invite_token(client) -> str:
    """Совместимое имя для тестов: возвращает payload из bot deep-link."""
    return await invite_payload(client)


async def register_staff(
    client,
    telegram_id: int,
    full_name: str,
    invite: str | None = None,
    username: str | None = None,
    inviter=None,
) -> dict:
    """Регистрация нового сотрудника через Telegram-бота. Возвращает пользователя.

    inviter — уже авторизованный клиент обладателя особой роли, который создаёт приглашение.
    """
    from app.db import SessionLocal
    from app.services.bot_actions import handle_bot_start, handle_bot_text

    payload = invite
    if payload is None:
        payload = await invite_payload(inviter or client)
    if not payload.startswith("invite_"):
        payload = "invite_" + payload
    async with SessionLocal() as db:
        reply = await handle_bot_start(
            db, payload, telegram_id, telegram_id, username
        )
    assert "Введите имя" in reply, reply
    async with SessionLocal() as db:
        reply = await handle_bot_text(db, telegram_id, full_name)
    assert reply and "зарегистрированы" in reply, reply
    # После регистрации в боте человек входит на сайт уже как существующий.
    data = await login_existing(client, telegram_id, username)
    assert data["status"] == "authenticated", data
    return data["user"]


async def me(client) -> dict:
    response = await client.get("/api/auth/me")
    assert response.status_code == 200, response.text
    return response.json()


async def make_template(client, zones: dict[str, list[str]]) -> dict:
    """Создать шаблон через API. zones: {зона: [пункты]}."""
    response = await client.get("/api/template")
    assert response.status_code == 200, response.text
    template = response.json()
    for zone_name, items in zones.items():
        response = await client.post(
            "/api/template/zones", json={"name": zone_name, "version": template["version"]}
        )
        assert response.status_code == 200, response.text
        template = response.json()
        zone = next(z for z in template["zones"] if z["name"] == zone_name)
        for item_name in items:
            response = await client.post(
                f"/api/template/zones/{zone['id']}/items",
                json={"name": item_name, "version": template["version"]},
            )
            assert response.status_code == 200, response.text
            template = response.json()
    return template


async def add_staff(
    telegram_id: int,
    full_name: str,
    *,
    bot: bool = False,
    enabled: bool = True,
) -> dict:
    """Быстрое создание сотрудника в БД для тестов рассылок."""
    from app.core.timeutils import now_utc
    from app.core.validation import name_key
    from app.db import SessionLocal
    from app.models import User

    async with SessionLocal() as db:
        user = User(
            telegram_user_id=telegram_id,
            full_name=full_name,
            name_key=name_key(full_name),
            is_enabled=enabled,
            telegram_chat_id=telegram_id if bot else None,
            bot_connected_at=now_utc() if bot else None,
            created_at=now_utc(),
            updated_at=now_utc(),
        )
        db.add(user)
        await db.commit()
        return {"id": user.id, "telegram_id": telegram_id, "full_name": full_name, "version": user.version}


async def connect_bot_direct(user_id: int, telegram_chat_id: int) -> None:
    from app.db import SessionLocal
    from app.models import User

    async with SessionLocal() as db:
        user = await db.get(User, user_id)
        user.telegram_chat_id = telegram_chat_id
        await db.commit()


async def create_executor_via_bot(client, name: str, telegram_id: int) -> dict:
    """Ответственный создаёт приглашение, бот регистрирует исполнителя."""
    from app.db import SessionLocal
    from app.services.bot_actions import handle_bot_start, handle_bot_text

    response = await client.post("/api/executors/invitations")
    assert response.status_code == 200, response.text
    url = response.json()["url"]
    raw_token = url.split("start=exec_", 1)[1]
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, f"exec_{raw_token}", telegram_id, telegram_id)
    assert "Введите имя" in reply, reply
    async with SessionLocal() as db:
        reply = await handle_bot_text(db, telegram_id, name)
    assert "Имя сохранено" in reply, reply
    # Находим исполнителя через API
    response = await client.get("/api/executors")
    assert response.status_code == 200, response.text
    executor = next(e for e in response.json()["items"] if e["name"] == name)
    return executor
