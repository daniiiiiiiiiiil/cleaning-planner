from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select, update

from app.core.constants import MSG_DATE_BUSY, MSG_EMPTY_TEMPLATE
from app.core.timeutils import day_month, local_dt_utc, local_now, now_utc
from app.db import SessionLocal
from app.models import Cleaning, CleaningItem, ReminderSettings
from app.services.jobs import create_due_checklists
from tests.conftest import future, new_client, today
from tests.helpers import login_admin, make_template


async def test_one_off_validation_occupied_and_cancel_frees_date(client):
    await login_admin(client)
    # Без единого пункта шаблона назначать нельзя
    r = await client.post("/api/schedule/one-off", json={"date": future(1).isoformat(), "executor_id": None})
    assert r.status_code == 409
    assert r.json()["detail"] == MSG_EMPTY_TEMPLATE
    repeat = (await client.get("/api/schedule")).json()["repeat"]
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [1], "default_executor_id": None, "version": repeat["version"]},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == MSG_EMPTY_TEMPLATE

    await make_template(client, {"Кухня": ["Протереть столешницу", "Вымыть холодильник"]})

    # Границы дат: от сегодня до +366 включительно
    r = await client.post(
        "/api/schedule/one-off", json={"date": (today() - timedelta(days=1)).isoformat(), "executor_id": None}
    )
    assert r.status_code == 422
    r = await client.post(
        "/api/schedule/one-off", json={"date": future(367).isoformat(), "executor_id": None}
    )
    assert r.status_code == 422
    r = await client.post("/api/schedule/one-off", json={"date": future(366).isoformat(), "executor_id": None})
    assert r.status_code == 200, r.text
    far = r.json()

    day = future(5)
    r = await client.post("/api/schedule/one-off", json={"date": day.isoformat(), "executor_id": None})
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["status"] == "planned" and first["status_label"] == "Запланирована"
    assert first["executor_unassigned"] is True
    assert first["executor"] is None
    assert first["items_total"] == 0
    assert first["calendar_state"] == "unsynced" and first["calendar_label"] == "Не синхронизировано"
    assert first["color"] == "blue"
    # На будущую дату снимок ещё не создаётся, но карточка показывает план по шаблону.
    detail = (await client.get(f"/api/cleanings/{first['id']}")).json()
    assert detail["is_preview"] is True and len(detail["items"]) == 2 and detail["can_edit"] is False

    # Занятая дата
    r = await client.post("/api/schedule/one-off", json={"date": day.isoformat(), "executor_id": None})
    assert r.status_code == 409
    assert r.json()["detail"] == MSG_DATE_BUSY

    # Отменённая уборка дату не занимает
    r = await client.post(f"/api/cleanings/{first['id']}/cancel", json={"version": first["version"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled" and r.json()["color"] == "grey"
    r = await client.post("/api/schedule/one-off", json={"date": day.isoformat(), "executor_id": None})
    assert r.status_code == 200, r.text
    replacement = r.json()
    assert replacement["id"] != first["id"]
    # На ту же дату снова нельзя
    r = await client.post("/api/schedule/one-off", json={"date": day.isoformat(), "executor_id": None})
    assert r.status_code == 409

    # Отменённую переносить/отменять нельзя
    r = await client.post(
        f"/api/cleanings/{first['id']}/cancel", json={"version": first["version"] + 1}
    )
    assert r.status_code == 409
    r = await client.post(
        f"/api/cleanings/{first['id']}/move",
        json={"date": future(8).isoformat(), "version": first["version"] + 1},
    )
    assert r.status_code == 409


async def test_move_rules_same_cleaning_and_snapshot_on_today(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол", "Вымыть холодильник"]})
    r = await client.post("/api/schedule/one-off", json={"date": future(4).isoformat(), "executor_id": None})
    c = r.json()
    r = await client.post("/api/schedule/one-off", json={"date": future(6).isoformat(), "executor_id": None})
    other = r.json()

    # На занятую дату нельзя
    r = await client.post(
        f"/api/cleanings/{c['id']}/move", json={"date": future(6).isoformat(), "version": c["version"]}
    )
    assert r.status_code == 409
    assert r.json()["detail"] == MSG_DATE_BUSY
    # В прошлое нельзя
    r = await client.post(
        f"/api/cleanings/{c['id']}/move",
        json={"date": (today() - timedelta(days=1)).isoformat(), "version": c["version"]},
    )
    assert r.status_code == 422

    # Перенос — та же уборка
    r = await client.post(
        f"/api/cleanings/{c['id']}/move", json={"date": future(7).isoformat(), "version": c["version"]}
    )
    assert r.status_code == 200, r.text
    moved = r.json()
    assert moved["id"] == c["id"] and moved["date"] == future(7).isoformat()
    assert moved["version"] == c["version"] + 1

    # Перенос на сегодня создаёт снимок сразу
    r = await client.post(
        f"/api/cleanings/{moved['id']}/move",
        json={"date": today().isoformat(), "version": moved["version"]},
    )
    assert r.status_code == 200, r.text
    today_cleaning = r.json()
    assert today_cleaning["is_today"] is True and today_cleaning["items_total"] == 2
    detail = (await client.get(f"/api/cleanings/{moved['id']}")).json()
    assert detail["can_edit"] is True and detail["counts"]["total"] == 2

    # Сегодняшнюю перенести уже нельзя
    r = await client.post(
        f"/api/cleanings/{moved['id']}/move",
        json={"date": future(8).isoformat(), "version": today_cleaning["version"]},
    )
    assert r.status_code == 409

    # Занятую завершённой уборкой дату тоже нельзя занять
    r = await client.get(f"/api/cleanings/{moved['id']}")
    detail = r.json()
    r = await client.post(
        f"/api/cleanings/{moved['id']}/complete", json={"version": detail["version"]}
    )
    assert r.status_code == 200
    r = await client.post("/api/schedule/one-off", json={"date": today().isoformat(), "executor_id": None})
    assert r.status_code == 409
    assert r.json()["detail"] == MSG_DATE_BUSY


async def test_snapshot_copied_at_midnight_and_template_edits_do_not_affect_past(client):
    await login_admin(client)
    template = await make_template(client, {"Кухня": ["Пункт A"]})
    r = await client.post("/api/schedule/one-off", json={"date": future(1).isoformat(), "executor_id": None})
    cleaning = r.json()
    item_id = template["zones"][0]["items"][0]["id"]
    r = await client.patch(
        f"/api/template/items/{item_id}", json={"name": "Пункт B", "version": template["version"]}
    )
    template = r.json()

    # Будущая уборка ещё без снимка, но показывает актуальный план шаблона.
    preview = (await client.get(f"/api/cleanings/{cleaning['id']}")).json()
    assert preview["is_preview"] is True
    assert [i["item_name"] for i in preview["items"]] == ["Пункт B"]

    # Наступает 00:00 дня уборки: создаётся копия актуального шаблона
    async with SessionLocal() as db:
        c = await db.get(Cleaning, cleaning["id"])
        c.date = today()
        c.reminder_due_at = None  # не относится к проверке снимка
        await db.commit()
    async with SessionLocal() as db:
        created = await create_due_checklists(db, now=now_utc())
        assert created == 1
    detail = (await client.get(f"/api/cleanings/{cleaning['id']}")).json()
    assert [i["item_name"] for i in detail["items"]] == ["Пункт B"]

    # Правим шаблон после создания снимка — сегодняшний чек-лист не меняется
    item2 = template["zones"][0]["items"][0]["id"]
    r = await client.patch(
        f"/api/template/items/{item2}", json={"name": "Пункт C", "version": template["version"]}
    )
    template = r.json()
    r = await client.post(
        f"/api/template/zones/{template['zones'][0]['id']}/items",
        json={"name": "Новый пункт", "version": template["version"]},
    )
    detail2 = (await client.get(f"/api/cleanings/{cleaning['id']}")).json()
    assert [i["item_name"] for i in detail2["items"]] == ["Пункт B"]


async def test_reminder_settings_validation_and_recalculation(client):
    await login_admin(client)
    r = await client.get("/api/reminder-settings")
    assert r.status_code == 200
    settings = r.json()
    assert settings["text"] == "Уберите посуду со столов и личные вещи с пола"
    assert settings["time"] == "16:00" and settings["version"] == 1

    r = await client.put(
        "/api/reminder-settings",
        json={"text": "коротко", "time": "16:00", "version": settings["version"]},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Текст напоминания: от 10 до 500 символов"
    r = await client.put(
        "/api/reminder-settings",
        json={"text": "Достаточно длинный текст напоминания", "time": "25:99", "version": settings["version"]},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Время отправки: формат ЧЧ:ММ"
    r = await client.put(
        "/api/reminder-settings",
        json={"text": "Достаточно длинный текст напоминания", "time": "09:15", "version": settings["version"]},
    )
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["text"] == "Достаточно длинный текст напоминания"
    assert updated["time"] == "09:15" and updated["version"] == 2
    # Старая версия — конфликт
    r = await client.put(
        "/api/reminder-settings",
        json={"text": "Достаточно длинный текст напоминания", "time": "09:15", "version": settings["version"]},
    )
    assert r.status_code == 409

    await make_template(client, {"Кухня": ["Протереть стол"]})
    r = await client.post("/api/schedule/one-off", json={"date": future(3).isoformat(), "executor_id": None})
    cleaning = r.json()
    async with SessionLocal() as db:
        c = await db.get(Cleaning, cleaning["id"])
        assert c.reminder_due_at == local_dt_utc(future(2), 9, 15)

    # Меняем время — новые настройки действуют на ещё не отправленное напоминание
    r = await client.put(
        "/api/reminder-settings",
        json={"text": "Достаточно длинный текст напоминания", "time": "08:30", "version": updated["version"]},
    )
    assert r.status_code == 200
    updated2 = r.json()
    async with SessionLocal() as db:
        c = await db.get(Cleaning, cleaning["id"])
        assert c.reminder_due_at == local_dt_utc(future(2), 8, 30)

    # Если новое время для завтрашней уборки уже прошло — отправка не позже 5 минут (сразу)
    r = await client.post("/api/schedule/one-off", json={"date": future(1).isoformat(), "executor_id": None})
    tomorrow_cleaning = r.json()
    past_minutes = max((local_now().hour * 60 + local_now().minute - 1) % (24 * 60), 0)
    # гарантируем, что время в прошлом: берём 00:01, если сейчас не 00:00
    if local_now().hour == 0 and local_now().minute == 0:
        past_time = "00:00"
    else:
        past_time = "00:01"
    r = await client.put(
        "/api/reminder-settings",
        json={"text": "Достаточно длинный текст напоминания", "time": past_time, "version": updated2["version"]},
    )
    assert r.status_code == 200, r.text
    async with SessionLocal() as db:
        c = await db.get(Cleaning, tomorrow_cleaning["id"])
        assert c.reminder_due_at is not None
        assert c.reminder_due_at <= now_utc() + timedelta(seconds=5)
