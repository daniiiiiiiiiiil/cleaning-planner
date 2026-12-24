from __future__ import annotations

import asyncio
from datetime import timedelta

from sqlalchemy import func, select

from app.core.constants import (
    MSG_DATE_BUSY,
    ROLE_ACCOUNTING,
    ROLE_CLEANING,
)
from app.core.timeutils import now_utc
from app.db import SessionLocal
from app.models import Cleaning, Notification
from app.services.bot_actions import handle_bot_start, handle_bot_text
from app.services.jobs import run_tick
from tests.conftest import at_local, future, new_client, today
from tests.fakes import FakeCalendarGateway, FakeSender
from tests.helpers import (
    add_staff,
    create_executor_via_bot,
    login_admin,
    make_template,
    me,
    register_staff,
)


async def _one_off(client, **body):
    payload = {"executor_id": None, "start_time": "09:00", "place": "Офис"}
    payload.update(body)
    if "date" in payload and not isinstance(payload["date"], str):
        payload["date"] = payload["date"].isoformat()
    return await client.post("/api/schedule/one-off", json=payload)


async def _notes_for(cleaning_id: int, kind: str) -> list[Notification]:
    async with SessionLocal() as db:
        return list(
            (
                await db.execute(
                    select(Notification)
                    .where(Notification.cleaning_id == cleaning_id, Notification.kind == kind)
                    .order_by(Notification.id)
                )
            ).scalars().all()
        )


async def test_invitation_types_assign_role_and_enforce_permissions(client):
    await login_admin(client)
    async with new_client() as accounting:
        accountant = await register_staff(accounting, 7001, "Бухгалтер", inviter=client)
        rows = {u["id"]: u for u in (await client.get("/api/users")).json()["users"]}
        r = await client.post(
            f"/api/system/roles/{ROLE_ACCOUNTING}/first-holder",
            json={"user_id": accountant["id"], "version": rows[accountant["id"]]["version"]},
        )
        assert r.status_code == 200, r.text
        info = await me(accounting)
        assert ROLE_ACCOUNTING in info["roles"] and ROLE_CLEANING not in info["roles"]

        # Любая особая роль может пригласить обычного сотрудника.
        r = await accounting.post("/api/users/invitations", json={"invite_type": "employee"})
        assert r.status_code == 200, r.text
        assert r.json()["url"].startswith("https://t.me/office_test_bot?start=invite_")
        assert r.json()["ttl_days"] == 7
        # Но не ответственного за уборку и не исполнителя.
        for kind in ("cleaning_responsible", "executor"):
            r = await accounting.post("/api/users/invitations", json={"invite_type": kind})
            assert r.status_code == 403, (kind, r.text)

    # Ответственный за уборку может создать ссылку с автоматическим назначением роли.
    r = await client.post(
        "/api/users/invitations", json={"invite_type": "cleaning_responsible"}
    )
    assert r.status_code == 200, r.text
    responsible_invite = r.json()
    assert responsible_invite["invite_type"] == "cleaning_responsible"
    assert responsible_invite["role_code"] == ROLE_CLEANING
    assert responsible_invite["ttl_days"] == 7
    assert responsible_invite["url"].startswith("https://t.me/office_test_bot?start=invite_")
    token = responsible_invite["url"].split("start=", 1)[1]
    async with new_client() as responsible:
        registered = await register_staff(
            responsible, 7002, "Новый Ответственный", invite=token
        )
        info = await me(responsible)
        assert ROLE_CLEANING in info["roles"]
        assert info["role_labels"] == ["Ответственный за уборку"]

    # Обычная ссылка роль не выдаёт.
    r = await client.post("/api/users/invitations", json={"invite_type": "employee"})
    employee_invite = r.json()
    token = employee_invite["url"].split("start=", 1)[1]
    async with new_client() as employee:
        new_employee = await register_staff(employee, 7003, "Обычный Сотрудник", invite=token)
        assert (await me(employee))["roles"] == []

    # Тип «Исполнитель (уборщик)» через тот же выбор типа создаёт exec_-ссылку в бота.
    r = await client.post("/api/users/invitations", json={"invite_type": "executor"})
    assert r.status_code == 200, r.text
    executor_invite = r.json()
    assert executor_invite["invite_type"] == "executor" and executor_invite["ttl_days"] == 7
    assert "start=exec_" in executor_invite["url"]
    raw = executor_invite["url"].split("start=exec_", 1)[1]
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, f"exec_{raw}", 7004, 7004)
    assert "Введите имя" in reply
    async with SessionLocal() as db:
        reply = await handle_bot_text(db, 7004, "Новый Исполнитель")
    assert "Имя сохранено" in reply
    executors = (await client.get("/api/executors")).json()["items"]
    assert any(e["name"] == "Новый Исполнитель" for e in executors)
    users = (await client.get("/api/users")).json()["users"]
    assert not any(u["id"] == new_employee["id"] and u["roles"] for u in users)
    assert all(u["full_name"] != "Новый Исполнитель" for u in users)


async def test_single_shared_template_is_used_for_all_cleanings(client):
    await login_admin(client)
    main = await make_template(client, {"Кухня": ["Протереть стол"]})
    assert main["name"] == "Основной"

    # Создать независимый шаблон или удалить/переименовать общий нельзя.
    r = await client.post("/api/templates", json={"name": "Генеральная уборка"})
    assert r.status_code == 405
    r = await client.patch(
        f"/api/templates/{main['id']}", json={"name": "Другой", "version": main["version"]}
    )
    assert r.status_code in (404, 405, 409)
    r = await client.delete(f"/api/templates/{main['id']}?version={main['version']}")
    assert r.status_code in (404, 405, 409)
    template_list = (await client.get("/api/templates")).json()["items"]
    assert [t["id"] for t in template_list] == [main["id"]]
    async with SessionLocal() as db:
        from app.models import CleaningTemplate

        assert await db.scalar(select(func.count()).select_from(CleaningTemplate)) == 1

    # Добавляем зону и пункт в тот же общий шаблон — они видны всем уборкам.
    r = await client.post(
        "/api/template/zones",
        json={"name": "Кухня", "version": main["version"]},
    )
    assert r.status_code == 422, r.text
    r = await client.post(
        "/api/template/zones", json={"name": "Зал", "version": main["version"]}
    )
    assert r.status_code == 200, r.text
    template = r.json()
    hall_id = next(z["id"] for z in template["zones"] if z["name"] == "Зал")
    r = await client.post(
        f"/api/template/zones/{hall_id}/items",
        json={"name": "Пропылесосить", "version": template["version"]},
    )
    assert r.status_code == 200, r.text
    template = r.json()

    # template_id в старом запросе игнорируется: шаблон всё равно один общий.
    r = await _one_off(
        client,
        date=future(1),
        template_id=999999,
        start_time="14:30",
        place="Офис",
    )
    assert r.status_code == 200, r.text
    cleaning = r.json()
    assert cleaning["template_id"] == main["id"]
    assert cleaning["template_name"] == "Основной"
    assert cleaning["start_time"] == "14:30" and cleaning["place"] == "Офис"
    detail = (await client.get(f"/api/cleanings/{cleaning['id']}")).json()
    assert detail["is_preview"] is True
    assert [i["item_name"] for i in detail["items"]] == [
        "Протереть стол",
        "Пропылесосить",
    ]
    main_after = (await client.get(f"/api/template?template_id={main['id']}")).json()
    assert {i["name"] for z in main_after["zones"] for i in z["items"]} == {
        "Протереть стол",
        "Пропылесосить",
    }


async def test_one_cleaning_per_date_and_concurrent_create_is_protected(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    anna = await create_executor_via_bot(client, "Анна", 910301)
    day = future(2)
    r = await _one_off(
        client,
        date=day,
        executor_id=anna["id"],
        start_time="09:00",
        place="Кухня",
    )
    assert r.status_code == 200, r.text
    first = r.json()

    # Та же дата с другим временем, местом или исполнителем — всё равно занята.
    for extra in (
        {"executor_id": anna["id"], "start_time": "10:00", "place": "Зал"},
        {"executor_id": None, "start_time": "09:00", "place": "Кухня"},
        {"executor_id": anna["id"], "start_time": "09:00", "place": "Склад"},
    ):
        r = await _one_off(client, date=day, **extra)
        assert r.status_code == 409, (extra, r.text)
        assert r.json()["detail"] == MSG_DATE_BUSY

    # После отмены дата свободна, а отменённая уборка остаётся в истории.
    r = await client.post(
        f"/api/cleanings/{first['id']}/cancel", json={"version": first["version"]}
    )
    assert r.status_code == 200, r.text
    r = await _one_off(client, date=day, start_time="10:30", place="Зал")
    assert r.status_code == 200, r.text
    second = r.json()

    # Конкурентные запросы на одну новую дату: проходит ровно один, второй — 409.
    async def create_same_date(index: int):
        return await _one_off(
            client,
            date=future(5),
            start_time=f"{9 + index:02d}:00",
            place=f"Кабинет {index}",
        )

    responses = await asyncio.gather(create_same_date(0), create_same_date(1))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert next(r for r in responses if r.status_code == 409).json()["detail"] == MSG_DATE_BUSY
    async with SessionLocal() as db:
        count = await db.scalar(
            select(func.count())
            .select_from(Cleaning)
            .where(Cleaning.date == future(5), Cleaning.status != "cancelled")
        )
    assert count == 1
    overview = (await client.get("/api/schedule")).json()
    assert [c["id"] for c in overview["cleanings"] if c["date"] == day.isoformat()] == [
        second["id"]
    ]


async def test_one_global_reminder_is_sent_to_all_staff_with_bot(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    first_user = await add_staff(7101, "Первый Сотрудник", bot=True)
    second_user = await add_staff(7102, "Второй Сотрудник", bot=True)
    third_user = await add_staff(7103, "Третий Сотрудник", bot=True)

    settings = (await client.get("/api/reminder-settings")).json()
    assert settings["time"] == "16:00"
    assert settings["text"] == "Уберите посуду со столов и личные вещи с пола"
    assert "template_id" not in settings
    assert "recipients_all" not in settings
    assert "recipient_ids" not in settings

    c1 = (await _one_off(client, date=future(1), start_time="08:00", place="Зал A")).json()
    c2 = (await _one_off(client, date=future(3), start_time="09:10", place="Главный зал")).json()
    async with SessionLocal() as db:
        due_before = (await db.get(Cleaning, c2["id"])).reminder_due_at
        assert due_before == at_local(future(2), 16, 0)

    # Дополнительные поля старого API не создают вторую настройку: она одна.
    r = await client.put(
        "/api/reminder-settings",
        json={
            "text": "Новый общий текст напоминания",
            "time": "00:01",
            "version": settings["version"],
            "template_id": 999,
            "recipients_all": False,
            "recipient_ids": [first_user["id"]],
        },
    )
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["time"] == "00:01" and updated["text"] == "Новый общий текст напоминания"
    assert "recipients_all" not in updated and "recipient_ids" not in updated
    again = (await client.get("/api/reminder-settings")).json()
    assert again["version"] == updated["version"] and again["time"] == "00:01"
    async with SessionLocal() as db:
        assert (await db.get(Cleaning, c1["id"])).reminder_due_at <= now_utc() + timedelta(seconds=5)
        assert (await db.get(Cleaning, c2["id"])).reminder_due_at == at_local(future(2), 0, 1)

    sender = FakeSender()
    await run_tick(now=now_utc(), sender=sender, gateway=FakeCalendarGateway())
    notes = await _notes_for(c1["id"], "staff_reminder")
    assert {n.user_id for n in notes} == {
        first_user["id"],
        second_user["id"],
        third_user["id"],
    }
    assert all(n.status == "sent" for n in notes)
    assert await _notes_for(c2["id"], "staff_reminder") == []
    await run_tick(
        now=at_local(future(2), 0, 1), sender=sender, gateway=FakeCalendarGateway()
    )
    notes = await _notes_for(c2["id"], "staff_reminder")
    assert {n.user_id for n in notes} == {
        first_user["id"],
        second_user["id"],
        third_user["id"],
    }
    assert all(n.status == "sent" for n in notes)
