from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.core.constants import (
    MSG_DUPLICATE_CLEANING,
    ROLE_ACCOUNTING,
    ROLE_CLEANING,
    STATUS_PLANNED,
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


async def _new_template_with_item(client, name: str, zone: str, item: str) -> dict:
    r = await client.post("/api/templates", json={"name": name})
    assert r.status_code == 200, r.text
    template = r.json()
    r = await client.post(
        "/api/template/zones",
        json={"name": zone, "version": template["version"], "template_id": template["id"]},
    )
    assert r.status_code == 200, r.text
    template = r.json()
    zone_id = next(z["id"] for z in template["zones"] if z["name"] == zone)
    r = await client.post(
        f"/api/template/zones/{zone_id}/items",
        json={"name": item, "version": template["version"]},
    )
    assert r.status_code == 200, r.text
    return r.json()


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


async def test_multiple_templates_keep_existing_main_and_use_selected_for_cleaning(client):
    await login_admin(client)
    main = await make_template(client, {"Кухня": ["Протереть стол"]})
    assert main["name"] == "Основной"

    second = await _new_template_with_item(client, "Генеральная уборка", "Кухня", "Протереть люстру")
    assert second["id"] != main["id"] and second["name"] == "Генеральная уборка"
    assert second["total_items"] == 1
    assert [i["name"] for i in second["zones"][0]["items"]] == ["Протереть люстру"]

    # Одинаковое название зоны в разных шаблонах допустимо, внутри одного — нет.
    r = await client.post(
        "/api/template/zones",
        json={"name": "Кухня", "version": second["version"], "template_id": second["id"]},
    )
    assert r.status_code == 422, r.text

    main_detail = (await client.get(f"/api/template?template_id={main['id']}")).json()
    assert main_detail["name"] == "Основной"
    assert [i["name"] for i in main_detail["zones"][0]["items"]] == ["Протереть стол"]
    template_list = (await client.get("/api/templates")).json()["items"]
    assert {t["name"] for t in template_list} >= {"Основной", "Генеральная уборка"}

    # Переименование шаблона и независимые зоны/пункты.
    previous_version = second["version"]
    r = await client.patch(
        f"/api/templates/{second['id']}",
        json={"name": "Генеральная", "version": second["version"]},
    )
    assert r.status_code == 200, r.text
    second = r.json()
    assert second["name"] == "Генеральная" and second["version"] == previous_version + 1

    r = await _one_off(
        client,
        date=future(1),
        template_id=second["id"],
        start_time="14:30",
        place="Офис",
    )
    assert r.status_code == 200, r.text
    cleaning = r.json()
    assert cleaning["template_id"] == second["id"]
    assert cleaning["template_name"] == "Генеральная"
    assert cleaning["start_time"] == "14:30" and cleaning["place"] == "Офис"
    detail = (await client.get(f"/api/cleanings/{cleaning['id']}")).json()
    assert detail["is_preview"] is True
    assert [i["item_name"] for i in detail["items"]] == ["Протереть люстру"]

    # Основной шаблон не изменился.
    main_after = (await client.get(f"/api/template?template_id={main['id']}")).json()
    assert [i["name"] for i in main_after["zones"][0]["items"]] == ["Протереть стол"]


async def test_multiple_cleanings_same_date_allowed_but_exact_copy_is_rejected(client):
    await login_admin(client)
    template = await make_template(client, {"Кухня": ["Протереть стол"]})
    anna = await create_executor_via_bot(client, "Анна", 910301)
    day = future(2)
    payloads = [
        {"executor_id": anna["id"], "start_time": "09:00", "place": "Кухня"},
        {"executor_id": anna["id"], "start_time": "10:00", "place": "Зал"},
        {"executor_id": None, "start_time": "09:00", "place": "Кухня"},
        {"executor_id": anna["id"], "start_time": "09:00", "place": "Склад"},
    ]
    created = []
    for extra in payloads:
        r = await _one_off(client, date=day, template_id=template["id"], **extra)
        assert r.status_code == 200, (extra, r.text)
        created.append(r.json())
    assert len({c["id"] for c in created}) == 4
    assert all(c["date"] == day.isoformat() for c in created)

    # Точная копия: тот же исполнитель, дата, время и место — запрещена.
    for extra in (payloads[0], payloads[2]):
        r = await _one_off(client, date=day, template_id=template["id"], **extra)
        assert r.status_code == 409
        assert r.json()["detail"] == MSG_DUPLICATE_CLEANING

    overview = (await client.get("/api/schedule")).json()
    by_id = {c["id"]: c for c in overview["cleanings"]}
    assert all(c["id"] in by_id for c in created)
    # Новые назначения не отменяют и не заменяют старые.
    assert all(by_id[c["id"]]["status"] == STATUS_PLANNED for c in created)
    assert by_id[created[0]["id"]]["executor"]["id"] == anna["id"]
    assert by_id[created[0]["id"]]["place"] == "Кухня"
    assert by_id[created[0]["id"]]["start_time"] == "09:00"
    assert by_id[created[0]["id"]]["template_name"] == "Основной"

    detail = (await client.get(f"/api/cleanings/{created[0]['id']}")).json()
    assert detail["start_time"] == "09:00" and detail["place"] == "Кухня"
    assert detail["template_name"] == "Основной"
    assert [i["item_name"] for i in detail["items"]] == ["Протереть стол"]

    # Сообщение исполнителю содержит те же поля и список пунктов.
    sender = FakeSender()
    await run_tick(now=now_utc(), sender=sender, gateway=FakeCalendarGateway())
    messages = [m.text for m in sender.messages if m.chat_id == 910301]
    assert messages
    msg = next(text for text in messages if "Место: Кухня" in text and "Время: 09:00" in text)
    assert "Исполнитель: Анна" in msg
    assert "Что сделать:" in msg and "Кухня:" in msg and "Протереть стол" in msg


async def test_per_template_reminders_selected_recipients_and_cancel_move(client):
    await login_admin(client)
    main = await make_template(client, {"Кухня": ["Протереть стол"]})
    second = await _new_template_with_item(client, "Второй шаблон", "Зал", "Пропылесосить")
    first_user = await add_staff(7101, "Первый Сотрудник", bot=True)
    second_user = await add_staff(7102, "Второй Сотрудник", bot=True)
    third_user = await add_staff(7103, "Третий Сотрудник", bot=True)

    # До изменения настроек: у второго шаблона по умолчанию все сотрудники и 16:00.
    settings_second = (
        await client.get(f"/api/reminder-settings?template_id={second['id']}")
    ).json()
    assert settings_second["recipients_all"] is True
    assert settings_second["time"] == "16:00"
    assert settings_second["template_id"] == second["id"]

    c_second = (
        await _one_off(client, date=future(1), template_id=second["id"], start_time="08:00", place="Второй зал")
    ).json()
    c_main = (
        await _one_off(client, date=future(3), template_id=main["id"], start_time="09:10", place="Главный зал")
    ).json()
    async with SessionLocal() as db:
        row_second_before = await db.get(Cleaning, c_second["id"])
        row_main_before = await db.get(Cleaning, c_main["id"])
        due_second_before = row_second_before.reminder_due_at
        due_main_before = row_main_before.reminder_due_at
        assert due_main_before == at_local(future(2), 16, 0)

    # Нельзя выбрать «выбранных людей» без людей и с неизвестным id.
    r = await client.put(
        "/api/reminder-settings",
        json={
            "text": "Только для выбранных сотрудников",
            "time": "00:01",
            "version": settings_second["version"],
            "template_id": second["id"],
            "recipients_all": False,
            "recipient_ids": [],
        },
    )
    assert r.status_code == 422
    r = await client.put(
        "/api/reminder-settings",
        json={
            "text": "Только для выбранных сотрудников",
            "time": "00:01",
            "version": settings_second["version"],
            "template_id": second["id"],
            "recipients_all": False,
            "recipient_ids": [999999],
        },
    )
    assert r.status_code == 422

    r = await client.put(
        "/api/reminder-settings",
        json={
            "text": "Только для выбранных сотрудников",
            "time": "00:01",
            "version": settings_second["version"],
            "template_id": second["id"],
            "recipients_all": False,
            "recipient_ids": [first_user["id"]],
        },
    )
    assert r.status_code == 200, r.text
    updated_second = r.json()
    assert updated_second["recipients_all"] is False
    assert updated_second["recipient_ids"] == [first_user["id"]]
    assert updated_second["time"] == "00:01"

    # Настройки основного шаблона не изменились.
    main_settings = (
        await client.get(f"/api/reminder-settings?template_id={main['id']}")
    ).json()
    assert main_settings["time"] == "16:00" and main_settings["recipients_all"] is True
    assert main_settings["text"] == "Уберите посуду со столов и личные вещи с пола"

    # Пересчёт due затронул только уборки второго шаблона.
    async with SessionLocal() as db:
        assert (await db.get(Cleaning, c_second["id"])).reminder_due_at != due_second_before
        assert (await db.get(Cleaning, c_second["id"])).reminder_due_at <= now_utc() + timedelta(seconds=5)
        assert (await db.get(Cleaning, c_main["id"])).reminder_due_at == due_main_before

    c1 = (
        await _one_off(client, date=future(1), template_id=second["id"], start_time="09:00", place="Зал A")
    ).json()
    c2 = (
        await _one_off(client, date=future(1), template_id=second["id"], start_time="10:00", place="Зал B")
    ).json()
    sender = FakeSender()
    await run_tick(now=now_utc(), sender=sender, gateway=FakeCalendarGateway())

    for cid in (c1["id"], c2["id"], c_second["id"]):
        notes = await _notes_for(cid, "staff_reminder")
        assert {n.user_id for n in notes} == {first_user["id"]}
        assert all(n.status == "sent" for n in notes)
        assert all(n.user_id not in (second_user["id"], third_user["id"]) for n in notes)

    # Отмена и перенос — только тому, кому напоминание уже ушло.
    r = await client.post(
        f"/api/cleanings/{c1['id']}/cancel", json={"version": c1["version"]}
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/api/cleanings/{c2['id']}/move",
        json={"date": future(4).isoformat(), "version": c2["version"]},
    )
    assert r.status_code == 200, r.text

    cancel_notes = await _notes_for(c1["id"], "staff_cancel")
    move_notes = await _notes_for(c2["id"], "staff_move")
    assert cancel_notes and {n.user_id for n in cancel_notes} == {first_user["id"]}
    assert move_notes and {n.user_id for n in move_notes} == {first_user["id"]}
    # У выбранных не получавших напоминание сотрудников нет ни отмены, ни переноса.
    for notes in (cancel_notes, move_notes):
        assert all(n.user_id not in (second_user["id"], third_user["id"]) for n in notes)
