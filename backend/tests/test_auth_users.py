from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.config import settings
from app.core.constants import (
    MSG_ACCESS_ONLY_STAFF,
    MSG_INVITE_EXPIRED,
    MSG_LAST_ROLE,
    MSG_NAME_EXISTS,
)
from app.db import SessionLocal
from app.models import StaffInvitation, User, UserSession
from app.services.bot_actions import handle_bot_start
from app.services.users import register_disable_blocker, unregister_disable_blocker
from tests.conftest import ADMIN_TG_ID, new_client
from tests.helpers import (
    invite_token,
    login_admin,
    login_existing,
    make_widget,
    me,
    register_staff,
)


async def test_only_invited_can_enter(client):
    r = await client.post("/api/auth/telegram", json={"widget": make_widget(777001)})
    assert r.status_code == 403
    assert r.json()["detail"] == MSG_ACCESS_ONLY_STAFF


async def test_bad_signature_and_expired_auth_date(client):
    bad = make_widget(ADMIN_TG_ID)
    bad["hash"] = "0" * 64
    r = await client.post("/api/auth/telegram", json={"widget": bad})
    assert r.status_code == 401

    expired = make_widget(ADMIN_TG_ID, auth_date=int(time.time()) - 10000)
    r = await client.post("/api/auth/telegram", json={"widget": expired})
    assert r.status_code == 401
    assert "Срок" in r.json()["detail"]


async def test_replay_of_valid_payload_is_rejected(client):
    data = make_widget(ADMIN_TG_ID, unique=False)
    r = await client.post("/api/auth/telegram", json={"widget": data})
    assert r.status_code == 200
    async with new_client() as other:
        r2 = await other.post("/api/auth/telegram", json={"widget": data})
        assert r2.status_code == 401
        assert "уже использованы" in r2.json()["detail"]


async def test_staff_invitation_flow_and_expiry(client):
    admin = await login_admin(client)
    r = await client.post("/api/users/invitations")
    assert r.status_code == 200
    body = r.json()
    assert body["url"].startswith("https://testserver/invite/")
    token = body["url"].rsplit("/", 1)[-1]
    expires = datetime.fromisoformat(body["expires_at"])
    assert abs((expires - datetime.now(timezone.utc)) - timedelta(days=7)) < timedelta(minutes=1)

    # Публичная проверка ссылки
    r = await client.get(f"/api/public/invitations/{token}")
    assert r.status_code == 200

    async with new_client() as emp:
        r = await emp.post(
            "/api/auth/telegram",
            json={"widget": make_widget(2001, username="ivan"), "invite_token": token},
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "registration_required"
        reg_token = r.json()["registration_token"]
        # Неверная длина имени
        r = await emp.post(
            "/api/auth/register", json={"registration_token": reg_token, "full_name": " А "}
        )
        assert r.status_code == 422
        assert r.json()["detail"] == "Имя: от 2 до 60 символов"
        # Имя с пробелами по краям сохраняется обрезанным
        r = await emp.post(
            "/api/auth/register",
            json={"registration_token": reg_token, "full_name": "  Иван Петров  "},
        )
        assert r.status_code == 200, r.text
        assert r.json()["user"]["full_name"] == "Иван Петров"
        info = await me(emp)
        assert info["full_name"] == "Иван Петров"
        assert info["roles"] == []

        # Ссылка одноразовая: и страница, и повторное использование
        r = await client.get(f"/api/public/invitations/{token}")
        assert r.status_code == 410
        assert r.json()["detail"] == MSG_INVITE_EXPIRED
        async with new_client() as other:
            r = await other.post(
                "/api/auth/telegram",
                json={"widget": make_widget(2002), "invite_token": token},
            )
            assert r.status_code == 410
            assert r.json()["detail"] == MSG_INVITE_EXPIRED


async def test_expired_invitation_message(client):
    await login_admin(client)
    token = await invite_token(client)
    async with SessionLocal() as db:
        await db.execute(
            update(StaffInvitation).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        await db.commit()
    r = await client.get(f"/api/public/invitations/{token}")
    assert r.status_code == 410
    assert r.json()["detail"] == MSG_INVITE_EXPIRED
    async with new_client() as emp:
        r = await emp.post(
            "/api/auth/telegram", json={"widget": make_widget(3001), "invite_token": token}
        )
        assert r.status_code == 410
        assert r.json()["detail"] == MSG_INVITE_EXPIRED


async def test_duplicate_staff_name_message(client):
    await login_admin(client)
    async with new_client() as emp:
        await register_staff(emp, 4101, "Мария Иванова", inviter=client)
    token = await invite_token(client)
    async with new_client() as emp2:
        r = await emp2.post(
            "/api/auth/telegram", json={"widget": make_widget(4102), "invite_token": token}
        )
        reg = r.json()["registration_token"]
        r = await emp2.post(
            "/api/auth/register", json={"registration_token": reg, "full_name": "мария  иванова"}
        )
        assert r.status_code == 422
        assert r.json()["detail"] == MSG_NAME_EXISTS
        # Другой регистрационный токен с тем же приглашением тоже можно завершить до истечения
        r = await emp2.post(
            "/api/auth/register", json={"registration_token": reg, "full_name": "Мария Петрова"}
        )
        assert r.status_code == 200


async def test_existing_user_login_logout_and_session_sliding(client):
    await login_admin(client)
    cookie = client.cookies.get(settings.session_cookie_name)
    assert cookie
    async with SessionLocal() as db:
        session = (await db.execute(select(UserSession))).scalar_one()
        old_expiry = session.expires_at
        old_activity = session.last_activity_at
        assert old_expiry - old_activity >= timedelta(days=30) - timedelta(seconds=5)

    # /me продлевает сессию от последнего действия
    r = await client.get("/api/auth/me")
    assert r.status_code == 200
    async with SessionLocal() as db:
        session = (await db.execute(select(UserSession))).scalar_one()
        assert session.last_activity_at >= old_activity
        assert session.expires_at >= old_expiry

    # Выход отзывает сессию
    r = await client.post("/api/auth/logout")
    assert r.status_code == 200
    async with SessionLocal() as db:
        session = (await db.execute(select(UserSession))).scalar_one()
        assert session.revoked_at is not None
    r = await client.get("/api/auth/me")
    assert r.status_code == 401

    # Старый bearer-токен после отзыва не работает
    async with new_client() as other:
        r = await other.get("/api/auth/me", headers={"Authorization": f"Bearer {cookie}"})
        assert r.status_code == 401


async def test_expired_session_rejected(client):
    await login_admin(client)
    async with SessionLocal() as db:
        await db.execute(
            update(UserSession).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        await db.commit()
    r = await client.get("/api/auth/me")
    assert r.status_code == 401


class _FakeEquipmentBlocker:
    def __init__(self, target_id: int):
        self.target_id = target_id

    async def check(self, db, target):
        if target.id == self.target_id:
            return "Иван Соколов: закреплено 2 устройства. Сначала верните их или передайте другому"
        return None


async def test_people_roles_disable_and_blocker_interface(client):
    admin = await login_admin(client)
    async with new_client() as emp:
        user = await register_staff(emp, 5001, "Иван Соколов", inviter=client)
        emp_id = user["id"]
        emp_version = user["version"]
        emp_client = emp

        # Обычный сотрудник не может управлять людьми
        r = await emp.patch(f"/api/users/{admin['id']}/name", json={"full_name": "Другое Имя", "version": admin["version"]})
        assert r.status_code == 403
        r = await emp.get("/api/users")
        assert r.status_code == 403

        # Админ видит список, приглашение и роли
        r = await client.get("/api/users")
        assert r.status_code == 200
        data = r.json()
        names = [u["full_name"] for u in data["users"]]
        assert names == sorted(names, key=str.casefold)
        assert "Администратор Офиса" in names and "Иван Соколов" in names
        roles = {role["code"]: role for role in data["roles"]}
        assert roles["cleaning_responsible"]["holders_count"] == 1
        assert roles["cleaning_responsible"]["can_toggle"] is True
        assert roles["procurement_responsible"]["has_holder"] is False
        assert roles["procurement_responsible"]["can_assign_first"] is True

        # Выдать свою роль
        r = await client.patch(
            f"/api/users/{emp_id}/roles/cleaning_responsible",
            json={"enabled": True, "version": emp_version},
        )
        assert r.status_code == 200, r.text
        assert "cleaning_responsible" in r.json()["roles"]
        emp_version = r.json()["version"]
        r = await emp.get("/api/template")
        assert r.status_code == 200

        # Нельзя выдать чужую роль (нет у смотрящего)
        r = await emp.patch(
            f"/api/users/{emp_id}/roles/procurement_responsible",
            json={"enabled": True, "version": emp_version},
        )
        assert r.status_code == 403

        # Конфликт версий: второй видит «Данные уже изменили...»
        r = await client.patch(
            f"/api/users/{emp_id}/name",
            json={"full_name": "Иван Соколов", "version": emp_version - 1},
        )
        assert r.status_code == 409
        assert r.json()["detail"] == "Данные уже изменили. Показано текущее состояние"

        # Чужое имя меняет обладатель особой роли; пробелы обрезаются
        r = await client.patch(
            f"/api/users/{emp_id}/name",
            json={"full_name": "  Иван Соколов-Старший  ", "version": emp_version},
        )
        assert r.status_code == 200
        assert r.json()["full_name"] == "Иван Соколов-Старший"
        emp_version = r.json()["version"]

        # Сам себя переименовывает без особой роли (этот пользователь уже с ролью)
        r = await emp.patch(
            f"/api/users/{emp_id}/name", json={"full_name": "Иван Соколов", "version": emp_version}
        )
        assert r.status_code == 200
        emp_version = r.json()["version"]

        # Интерфейс проверки оборудования
        blocker = _FakeEquipmentBlocker(emp_id)
        register_disable_blocker(blocker)
        try:
            r = await client.patch(f"/api/users/{emp_id}/enabled", json={"enabled": False, "version": emp_version})
            assert r.status_code == 409
            assert r.json()["detail"] == (
                "Иван Соколов: закреплено 2 устройства. Сначала верните их или передайте другому"
            )
        finally:
            unregister_disable_blocker(blocker)

        # Отключить можно, сессии отзываются, вход запрещён
        r = await client.patch(f"/api/users/{emp_id}/enabled", json={"enabled": False, "version": emp_version})
        assert r.status_code == 200, r.text
        assert r.json()["is_enabled"] is False
        emp_version = r.json()["version"]
        r = await emp.get("/api/auth/me")
        assert r.status_code == 401
        async with new_client() as again:
            r = await again.post("/api/auth/telegram", json={"widget": make_widget(5001)})
            assert r.status_code == 403
            assert r.json()["detail"] == MSG_ACCESS_ONLY_STAFF
        # В списке у отключённого видна роль и статус
        r = await client.get("/api/users")
        target = next(u for u in r.json()["users"] if u["id"] == emp_id)
        assert target["is_enabled"] is False
        assert target["roles"] == ["cleaning_responsible"]

        # Включить обратно — доступ возвращается
        r = await client.patch(f"/api/users/{emp_id}/enabled", json={"enabled": True, "version": emp_version})
        assert r.status_code == 200
        r = await login_existing(emp, 5001)
        assert r["status"] == "authenticated"


async def test_last_holder_and_first_holder_rules(client):
    admin = await login_admin(client)
    second = new_client()
    second_user = await register_staff(second, 6001, "Второй Ответственный", inviter=client)
    async with new_client() as third:
        third_user = await register_staff(third, 6002, "Третий Сотрудник", inviter=client)
    # Даём второму роль уборки
    r = await client.get("/api/users")
    second_row = next(u for u in r.json()["users"] if u["id"] == second_user["id"])
    r = await client.patch(
        f"/api/users/{second_user['id']}/roles/cleaning_responsible",
        json={"enabled": True, "version": second_row["version"]},
    )
    assert r.status_code == 200
    second_version = r.json()["version"]
    r = await client.get("/api/users")
    admin_row = next(u for u in r.json()["users"] if u["id"] == admin["id"])

    # Админ снимает свою роль, пока есть второй обладатель
    r = await client.patch(
        f"/api/users/{admin['id']}/roles/cleaning_responsible",
        json={"enabled": False, "version": admin_row["version"]},
    )
    assert r.status_code == 200
    assert "cleaning_responsible" not in r.json()["roles"]

    # Теперь второй — единственный обладатель: снять с него роль нельзя
    r = await second.get("/api/users")
    assert r.status_code == 200
    second_row = next(u for u in r.json()["users"] if u["id"] == second_user["id"])
    second_version = second_row["version"]
    r = await second.patch(
        f"/api/users/{second_user['id']}/roles/cleaning_responsible",
        json={"enabled": False, "version": second_version},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == MSG_LAST_ROLE

    # Отключить единственного обладателя тоже нельзя
    r = await second.patch(
        f"/api/users/{second_user['id']}/enabled",
        json={"enabled": False, "version": second_version},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == MSG_LAST_ROLE

    # SYSTEM_ADMIN назначает первого обладателя роли, пока её нет ни у кого
    r = await client.post(
        "/api/system/roles/procurement_responsible/first-holder",
        json={"user_id": second_user["id"], "version": second_version},
    )
    assert r.status_code == 200, r.text
    assert "procurement_responsible" in r.json()["roles"]
    # Повторно первого назначить нельзя
    r = await client.post(
        "/api/system/roles/procurement_responsible/first-holder",
        json={"user_id": third_user["id"], "version": third_user["version"]},
    )
    assert r.status_code == 409

    # Нельзя распоряжаться ролью, которой у смотрящего нет
    r = await second.patch(
        f"/api/users/{third_user['id']}/roles/accounting_admin",
        json={"enabled": True, "version": third_user["version"]},
    )
    assert r.status_code == 403

    # Состояние системы доступно только SYSTEM_ADMIN
    r = await client.get("/api/system/status")
    assert r.status_code == 200
    body = r.json()
    assert body["users_total"] >= 3
    assert "cleanings" in body and "notifications" in body
    r = await second.get("/api/system/status")
    assert r.status_code == 403
    await second.aclose()


async def test_bot_connect_flow_and_people_label(client):
    admin = await login_admin(client)
    r = await client.post("/api/auth/connect-bot")
    assert r.status_code == 200
    url = r.json()["url"]
    assert url.startswith("https://t.me/office_test_bot?start=connect_")
    payload = url.split("start=", 1)[1]

    # Чужой Telegram не может привязать чужую ссылку
    async with SessionLocal() as db:
        from app.services.bot_actions import BOT_CONNECT_INVALID

        reply = await handle_bot_start(db, payload, 9999999, 9999999)
    assert reply == BOT_CONNECT_INVALID
    info = await me(client)
    assert info["bot_connected"] is False

    # Свой Telegram привязывает Chat ID
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, payload, ADMIN_TG_ID, ADMIN_TG_ID)
    assert "Бот подключён" in reply
    info = await me(client)
    assert info["bot_connected"] is True
    async with SessionLocal() as db:
        user = await db.get(User, admin["id"])
        assert user.telegram_chat_id == ADMIN_TG_ID
    r = await client.get("/api/users")
    assert next(u for u in r.json()["users"] if u["id"] == admin["id"])["bot_connected"] is True

    # Повторное использование ссылки подключения невозможно
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, payload, ADMIN_TG_ID, ADMIN_TG_ID)
    assert "больше не действует" in reply


def test_token_masking_helpers():
    from app.core.logging import mask_tokens

    masked = mask_tokens("GET /e/AbCdEfGhIjKlMnOpQrStUvWxYz0123456789?token=secret123456789")
    assert "AbCdEfGhIjKl" not in masked and "secret123456789" not in masked
    assert "/e/***" in masked
