from __future__ import annotations

from datetime import timedelta

from tests.conftest import ADMIN_TG_ID, future, new_client, today
from tests.helpers import login_admin, make_template, me, register_staff


async def test_template_validation_crud_and_reorder(client):
    await login_admin(client)
    r = await client.get("/api/template")
    template = r.json()
    assert template["is_empty"] and template["version"] == 1

    r = await client.post("/api/template/zones", json={"name": " А ", "version": template["version"]})
    assert r.status_code == 422
    assert r.json()["detail"] == "Название зоны: от 2 до 50 символов"
    r = await client.post("/api/template/zones", json={"name": "x" * 51, "version": template["version"]})
    assert r.status_code == 422

    r = await client.post("/api/template/zones", json={"name": "  Кухня  ", "version": template["version"]})
    assert r.status_code == 200
    template = r.json()
    assert template["zones"][0]["name"] == "Кухня"
    assert template["version"] == 2

    r = await client.post("/api/template/zones", json={"name": "кухня", "version": template["version"]})
    assert r.status_code == 422
    assert r.json()["detail"] == "Название зоны: такая зона уже есть в шаблоне"

    r = await client.post("/api/template/zones", json={"name": "Кухня", "version": template["version"] - 1})
    assert r.status_code == 409
    assert r.json()["detail"] == "Данные уже изменили. Показано текущее состояние"

    zone_id = template["zones"][0]["id"]
    r = await client.post(
        f"/api/template/zones/{zone_id}/items", json={"name": "Протереть стол", "version": template["version"]}
    )
    template = r.json()
    r = await client.post(
        f"/api/template/zones/{zone_id}/items", json={"name": "протереть стол", "version": template["version"]}
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Название пункта: такой пункт уже есть в зоне"
    r = await client.post(
        f"/api/template/zones/{zone_id}/items", json={"name": "x", "version": template["version"]}
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Название пункта: от 2 до 100 символов"

    tmpl = await make_template(client, {"Переговорка": ["Протереть стол", "Пропылесосить"]})
    assert [z["name"] for z in tmpl["zones"]] == ["Кухня", "Переговорка"]
    kitchen = tmpl["zones"][0]
    meeting = tmpl["zones"][1]

    # Переименование пункта и зоны
    item_id = meeting["items"][0]["id"]
    r = await client.patch(
        f"/api/template/items/{item_id}", json={"name": "Протереть столы", "version": tmpl["version"]}
    )
    tmpl = r.json()
    assert tmpl["zones"][1]["items"][0]["name"] == "Протереть столы"
    r = await client.patch(
        f"/api/template/zones/{meeting['id']}", json={"name": "Переговорная", "version": tmpl["version"]}
    )
    tmpl = r.json()
    assert tmpl["zones"][1]["name"] == "Переговорная"

    # Перестановка зон и пунктов
    r = await client.post(
        "/api/template/zones/reorder",
        json={"ids": [tmpl["zones"][1]["id"], tmpl["zones"][0]["id"]], "version": tmpl["version"]},
    )
    tmpl = r.json()
    assert [z["name"] for z in tmpl["zones"]] == ["Переговорная", "Кухня"]
    reordered_zone = tmpl["zones"][1]
    ids = [i["id"] for i in reordered_zone["items"]][::-1]
    r = await client.post(
        f"/api/template/zones/{reordered_zone['id']}/items/reorder",
        json={"ids": ids, "version": tmpl["version"]},
    )
    tmpl = r.json()
    assert [i["id"] for i in tmpl["zones"][1]["items"]] == ids

    # Удаление
    item_id = tmpl["zones"][0]["items"][0]["id"]
    r = await client.delete(f"/api/template/items/{item_id}?version={tmpl['version']}")
    tmpl = r.json()
    assert all(i["id"] != item_id for z in tmpl["zones"] for i in z["items"])
    zone_id = tmpl["zones"][1]["id"]
    r = await client.delete(f"/api/template/zones/{zone_id}?version={tmpl['version']}")
    tmpl = r.json()
    assert len(tmpl["zones"]) == 1
    assert tmpl["total_items"] == 1


async def test_employee_cannot_manage_template_or_cleanings(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Помыть пол"]})
    c = await client.post(
        "/api/schedule/one-off", json={"date": today().isoformat(), "executor_id": None}
    )
    cleaning = c.json()
    async with new_client() as emp:
        user = await register_staff(emp, 7101, "Обычный Сотрудник", inviter=client)
        assert user["roles"] == []
        r = await emp.get("/api/template")
        assert r.status_code == 403
        r = await emp.get("/api/schedule")
        assert r.status_code == 403
        r = await emp.get(f"/api/cleanings/{cleaning['id']}")
        assert r.status_code == 200
        detail = r.json()
        assert detail["can_edit"] is False and detail["can_correct"] is False
        item = detail["items"][0]
        r = await emp.patch(
            f"/api/cleanings/{cleaning['id']}/items/{item['id']}",
            json={"checked": True, "version": item["version"]},
        )
        assert r.status_code == 403
        r = await emp.post(
            f"/api/cleanings/{cleaning['id']}/complete", json={"version": detail["version"]}
        )
        assert r.status_code == 403
        r = await emp.get("/api/report")
        assert r.status_code == 403
        # Но история и календарь доступны
        r = await emp.get(f"/api/cleanings?start={today().isoformat()}&end={today().isoformat()}")
        assert r.status_code == 200
        assert len(r.json()["items"]) == 1


async def test_today_checklist_edits_status_and_corrections(client):
    admin = await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть столешницу", "Вымыть холодильник"], "Зал": ["Пропылесосить"]})
    r = await client.post("/api/schedule/one-off", json={"date": today().isoformat(), "executor_id": None})
    assert r.status_code == 200, r.text
    created = r.json()
    cid = created["id"]
    assert created["items_total"] == 3  # снимок создан сразу для сегодняшней уборки:
    # в summary до flush? проверим отдельным запросом.

    r = await client.get(f"/api/cleanings/{cid}")
    detail = r.json()
    assert detail["can_edit"] is True and detail["can_complete"] is True
    assert detail["counts"] == {"done": 0, "total": 3}
    assert detail["status"] == "planned"
    assert len(detail["zones"]) == 2

    items = {i["item_name"]: i for i in detail["items"]}
    fridge = items["Вымыть холодильник"]
    table = items["Протереть столешницу"]
    vacuum = items["Пропылесосить"]

    # Отметка ответственного: «Идёт», подпись с именем и временем
    r = await client.patch(
        f"/api/cleanings/{cid}/items/{fridge['id']}",
        json={"checked": True, "version": fridge["version"]},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "in_progress" and detail["status_label"] == "Идёт"
    fridge = next(i for i in detail["items"] if i["id"] == fridge["id"])
    assert fridge["is_checked"] is True
    assert fridge["checked_by_name"] == "Администратор Офиса"
    assert fridge["checked_label"].startswith("Администратор Офиса, ")
    assert detail["counts"]["done"] == 1

    # Снятие галочки не откатывает статус
    r = await client.patch(
        f"/api/cleanings/{cid}/items/{fridge['id']}",
        json={"checked": False, "version": fridge["version"]},
    )
    detail = r.json()
    assert detail["status"] == "in_progress"
    fridge = next(i for i in detail["items"] if i["id"] == fridge["id"])
    assert fridge["is_checked"] is False and fridge["checked_label"] is None

    # Комментарий — тоже отметка; пробелы по краям отбрасываются
    r = await client.patch(
        f"/api/cleanings/{cid}/items/{table['id']}",
        json={"comment": "  полка занята, не разобрали  ", "version": table["version"]},
    )
    detail = r.json()
    table = next(i for i in detail["items"] if i["id"] == table["id"])
    assert table["comment"] == "полка занята, не разобрали"
    assert detail["status"] == "in_progress"

    # Устаревшая версия пункта — 409
    r = await client.patch(
        f"/api/cleanings/{cid}/items/{table['id']}",
        json={"checked": True, "version": table["version"] - 1},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Данные уже изменили. Показано текущее состояние"

    # Слишком длинный комментарий
    r = await client.patch(
        f"/api/cleanings/{cid}/items/{vacuum['id']}",
        json={"comment": "я" * 301, "version": vacuum["version"]},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Комментарий: не больше 300 символов"

    # Ставим ещё галочку и завершаем вручную
    r = await client.patch(
        f"/api/cleanings/{cid}/items/{vacuum['id']}",
        json={"checked": True, "version": vacuum["version"]},
    )
    detail = r.json()
    vacuum = next(i for i in detail["items"] if i["id"] == vacuum["id"])
    r = await client.post(f"/api/cleanings/{cid}/complete", json={"version": detail["version"]})
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["status"] == "completed"
    assert detail["completion_type"] == "manual"
    assert detail["completed_label"].startswith("Уборка завершена в ")
    assert detail["can_edit"] is False and detail["can_complete"] is False and detail["can_correct"] is True
    assert detail["color"] == "yellow" and detail["has_missing"] is True

    # Повторное завершение запрещено
    r = await client.post(f"/api/cleanings/{cid}/complete", json={"version": detail["version"]})
    assert r.status_code == 409

    # Исправление ответственным: снимаем галочку у пункта, поставленного ранее
    vacuum = next(i for i in detail["items"] if i["id"] == vacuum["id"])
    original_time = vacuum["checked_at"]
    r = await client.patch(
        f"/api/cleanings/{cid}/items/{vacuum['id']}",
        json={"checked": False, "version": vacuum["version"]},
    )
    assert r.status_code == 200, r.text
    detail = r.json()
    vacuum = next(i for i in detail["items"] if i["id"] == vacuum["id"])
    assert vacuum["is_checked"] is False
    # Прежние автор и время сохраняются
    assert vacuum["checked_by_name"] == "Администратор Офиса"
    assert vacuum["checked_at"] == original_time
    assert vacuum["corrected_label"].startswith("Исправлено: Администратор Офиса, ")

    # Исправление комментария и выставление ранее снятой галочки
    fridge = next(i for i in detail["items"] if i["id"] == fridge["id"])
    r = await client.patch(
        f"/api/cleanings/{cid}/items/{fridge['id']}",
        json={"checked": True, "comment": "  разобрали полку  ", "version": fridge["version"]},
    )
    detail = r.json()
    fridge = next(i for i in detail["items"] if i["id"] == fridge["id"])
    assert fridge["is_checked"] is True and fridge["comment"] == "разобрали полку"
    assert fridge["corrected_label"].startswith("Исправлено: ")

    # Исправляем оставшиеся пункты: стол и возвращённая галочка холодильника
    for target_name in ("Протереть столешницу", "Пропылесосить"):
        target_item = next(i for i in detail["items"] if i["item_name"] == target_name)
        r = await client.patch(
            f"/api/cleanings/{cid}/items/{target_item['id']}",
            json={"checked": True, "version": target_item["version"]},
        )
        assert r.status_code == 200, r.text
        detail = r.json()

    # После исправлений всё выполнено → зелёный, отчёт учитывает исправленное состояние
    detail = (await client.get(f"/api/cleanings/{cid}")).json()
    assert detail["color"] == "green"
    assert detail["counts"]["done"] == 3
    r = await client.get(
        f"/api/report?start={today().isoformat()}&end={today().isoformat()}"
    )
    report = r.json()
    assert report["completed"] == 1 and report["rows"] == []


async def test_auto_close_and_not_done_rules(client):
    """В 00:00 следующего дня «Идёт» → «Завершена» авто, «Запланирована» → «Не проведена»."""
    from app.db import SessionLocal
    from app.models import Cleaning
    from app.core.timeutils import local_midnight_utc, now_utc
    from app.services.cleanings import create_snapshot
    from app.services.jobs import finalize_overdue
    from app.services.notifications import effective_reminder_text

    await login_admin(client)
    await make_template(client, {"Кухня": ["Помыть пол", "Вымыть холодильник"]})
    y1 = today() - timedelta(days=1)
    y2 = today() - timedelta(days=2)
    async with SessionLocal() as db:
        c1 = Cleaning(
            date=y1, status="in_progress", version=1, origin="one_off",
            calendar_state="synced", created_at=now_utc(), updated_at=now_utc(),
        )
        c2 = Cleaning(
            date=y2, status="planned", version=1, origin="one_off",
            calendar_state="synced", created_at=now_utc(), updated_at=now_utc(),
        )
        db.add_all([c1, c2])
        await db.flush()
        await create_snapshot(db, c1, now_utc())
        await create_snapshot(db, c2, now_utc())
        from sqlalchemy import select
        from app.models import CleaningItem
        items = (await db.execute(select(CleaningItem).where(CleaningItem.cleaning_id == c1.id))).scalars().all()
        items[0].is_checked = True
        items[0].checked_by_name = "Администратор Офиса"
        items[0].checked_at = now_utc()
        await db.commit()
        c1_id, c2_id = c1.id, c2.id

    async with SessionLocal() as db:
        changed = await finalize_overdue(db, now=now_utc())
        assert changed == 2
        c1 = await db.get(Cleaning, c1_id)
        c2 = await db.get(Cleaning, c2_id)
        assert c1.status == "completed" and c1.completion_type == "auto"
        assert c1.completed_at == local_midnight_utc(today())
        assert c2.status == "not_done"

    # Закрытая системой уборка: особая надпись, исправлять нельзя
    r = await client.get(f"/api/cleanings/{c1_id}")
    detail = r.json()
    assert detail["completed_label"] == "Уборка закрыта автоматически в конце дня"
    assert detail["color"] == "yellow"
    assert detail["can_correct"] is True  # завершённую (даже авто) ответственный исправляет
    r = await client.get(f"/api/cleanings/{c2_id}")
    detail2 = r.json()
    assert detail2["status_label"] == "Не проведена"
    assert detail2["color"] == "red"
    assert detail2["can_correct"] is False
    item = detail2["items"][0]
    r = await client.patch(
        f"/api/cleanings/{c2_id}/items/{item['id']}",
        json={"checked": True, "version": item["version"]},
    )
    assert r.status_code == 409
    assert "исправить нельзя" in r.json()["detail"]


async def test_today_cleaning_cannot_be_moved_but_can_be_cancelled_until_marked(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Помыть пол"]})
    r = await client.post("/api/schedule/one-off", json={"date": today().isoformat(), "executor_id": None})
    c = r.json()
    r = await client.post(
        f"/api/cleanings/{c['id']}/move", json={"date": future(1).isoformat(), "version": c["version"]}
    )
    assert r.status_code == 409
    assert "Сегодняшнюю уборку перенести нельзя" in r.json()["detail"]

    detail = (await client.get(f"/api/cleanings/{c['id']}")).json()
    item = detail["items"][0]
    r = await client.patch(
        f"/api/cleanings/{c['id']}/items/{item['id']}",
        json={"checked": True, "version": item["version"]},
    )
    assert r.status_code == 200
    detail = r.json()
    r = await client.post(f"/api/cleanings/{c['id']}/cancel", json={"version": detail["version"]})
    assert r.status_code == 409
    assert "Отменить можно только запланированную уборку" in r.json()["detail"]
