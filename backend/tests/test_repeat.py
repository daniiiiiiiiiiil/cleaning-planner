from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app.core.constants import STATUS_CANCELLED, STATUS_PLANNED
from app.core.timeutils import now_utc, weekdays_phrase
from app.db import SessionLocal
from app.models import Cleaning, Notification, RepeatSkipDate, ScheduleSettings
from app.services.jobs import topup_repeat
from tests.conftest import at_local, future, today
from tests.helpers import create_executor_via_bot, login_admin, make_template


async def _notes(kind: str | None = None) -> list[Notification]:
    async with SessionLocal() as db:
        stmt = select(Notification).order_by(Notification.id)
        if kind:
            stmt = stmt.where(Notification.kind == kind)
        return list((await db.execute(stmt)).scalars().all())


async def test_repeat_default_override_weekday_message_and_stop(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    anna = await create_executor_via_bot(client, "Анна", 940001)
    boris = await create_executor_via_bot(client, "Борис", 940002)
    viktor = await create_executor_via_bot(client, "Виктор", 940003)
    w1 = future(1).weekday()

    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [w1], "default_executor_id": anna["id"], "version": 1},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    assert overview["repeat"]["active"] is True
    assert overview["repeat"]["weekdays"] == [w1]
    assert overview["repeat"]["default_executor_id"] == anna["id"]
    expected_dates = [future(1 + 7 * k).isoformat() for k in range(8)]
    assert [c["date"] for c in overview["cleanings"]] == expected_dates
    assert all(c["executor"]["id"] == anna["id"] for c in overview["cleanings"])
    assert all(c["origin"] == "repeat" and c["repeat_managed"] for c in overview["cleanings"])

    # Выбор исполнителя по умолчанию: ровно одно сообщение с днями недели, не по сообщению на уборку
    week_notes = await _notes("executor_weekdays")
    assert len(week_notes) == 1
    assert week_notes[0].text == f"Уборка офиса {weekdays_phrase([w1])}."
    assert week_notes[0].executor_id == anna["id"]
    assert await _notes("executor_assign_date") == []

    repeat_version = overview["repeat"]["version"]
    # Смена исполнителя по умолчанию: все неурезанные (без ручной замены) уборки переходят к Борису
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [w1], "default_executor_id": boris["id"], "version": repeat_version},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    repeat_version = overview["repeat"]["version"]
    assert all(c["executor"]["id"] == boris["id"] for c in overview["cleanings"])
    week_notes = await _notes("executor_weekdays")
    assert len(week_notes) == 2
    assert week_notes[-1].executor_id == boris["id"]
    replaced = await _notes("executor_replaced")
    assert len(replaced) == 8 and all(n.executor_id == anna["id"] for n in replaced)

    # Ручная замена у отдельной уборки из повтора
    first = overview["cleanings"][0]
    r = await client.patch(
        f"/api/cleanings/{first['id']}/executor",
        json={"executor_id": viktor["id"], "version": first["version"]},
    )
    assert r.status_code == 200, r.text
    overridden = r.json()
    assert overridden["executor"]["id"] == viktor["id"]
    assert overridden["executor_overridden"] is True
    assign_notes = await _notes("executor_assign_date")
    assert len(assign_notes) == 1
    assert assign_notes[0].executor_id == viktor["id"]
    assert assign_notes[0].text == f"Уборка {overview['cleanings'][0]['date_label']}."

    # Меняем исполнителя по умолчанию обратно на Анну: ручная замена Виктору сохраняется
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [w1], "default_executor_id": anna["id"], "version": repeat_version},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    repeat_version = overview["repeat"]["version"]
    by_id = {c["id"]: c for c in overview["cleanings"]}
    assert by_id[first["id"]]["executor"]["id"] == viktor["id"]
    assert by_id[first["id"]]["executor_overridden"] is True
    for c in overview["cleanings"]:
        if c["id"] != first["id"]:
            assert c["executor"]["id"] == anna["id"]

    # Ручной перенос уборки повтора превращает её в разовую (остаётся при остановке повтора)
    moved_source = by_id[overview["cleanings"][1]["id"]]
    assert moved_source["executor"]["id"] == anna["id"]
    r = await client.post(
        f"/api/cleanings/{moved_source['id']}/move",
        json={"date": future(20).isoformat(), "version": moved_source["version"]},
    )
    assert r.status_code == 200, r.text
    moved = r.json()
    assert moved["repeat_managed"] is False
    # Раз на дате была уборка повтора — она в списке пропусков
    async with SessionLocal() as db:
        assert await db.get(RepeatSkipDate, future(8)) is not None

    # Разовая уборка и сегодняшняя уборка повтора также должны остаться после остановки
    r = await client.post("/api/schedule/one-off", json={"date": future(10).isoformat(), "executor_id": None})
    assert r.status_code == 200, r.text
    one_off = r.json()
    async with SessionLocal() as db:
        today_row = Cleaning(
            date=today(),
            status=STATUS_PLANNED,
            origin="repeat",
            repeat_managed=True,
            executor_id=anna["id"],
            version=1,
            calendar_state="synced",
            created_at=now_utc(),
            updated_at=now_utc(),
        )
        db.add(today_row)
        await db.commit()
        today_id = today_row.id

    # Остановить повтор
    r = await client.post("/api/schedule/repeat/stop", json={"version": repeat_version})
    assert r.status_code == 200, r.text
    stopped = r.json()
    assert stopped["repeat"]["active"] is False
    remaining_ids = {c["id"] for c in stopped["cleanings"]}
    # Уборка с ручной заменой исполнителя всё ещё уборка повтора — она тоже удалена.
    # Остаются: перенесённая вручную, разовая и сегодняшняя.
    assert remaining_ids == {moved["id"], one_off["id"], today_id}
    assert first["id"] not in remaining_ids
    assert moved["id"] in remaining_ids and today_id in remaining_ids

    async with SessionLocal() as db:
        rows = (
            await db.execute(select(Cleaning).where(Cleaning.origin == "repeat", Cleaning.repeat_managed.is_(True)))
        ).scalars().all()
        future_rows = [c for c in rows if c.date > today()]
        # Все будущие управляемые повтором уборки отменены и убраны из расписания
        assert all(c.status == STATUS_CANCELLED and c.hidden_from_schedule for c in future_rows)
        # Отмены по уже уведомлённым исполнителям поставлены в очередь
        cancel_notes = list((await db.execute(select(Notification).where(Notification.kind == "executor_cancel"))).scalars())
        assert len(cancel_notes) >= 1
        executor_ids = {n.executor_id for n in cancel_notes}
        assert anna["id"] in executor_ids and viktor["id"] in executor_ids
        # Управление повтором остановлено
        settings_row = await db.get(ScheduleSettings, 1)
        assert settings_row.repeat_active is False


async def test_repeat_weekday_change_skip_and_daily_topup(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    anna = await create_executor_via_bot(client, "Анна", 950001)
    w1 = future(1).weekday()
    w2 = future(2).weekday()
    assert w1 != w2
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [w1, w2], "default_executor_id": anna["id"], "version": 1},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    repeat_version = overview["repeat"]["version"]
    # В 56-дневном окне каждый день недели встречается 8 раз
    assert len(overview["cleanings"]) == 16
    assert [c["date"] for c in overview["cleanings"]] == sorted(c["date"] for c in overview["cleanings"])

    skipped_date = future(8)  # тот же день недели, что и завтра
    skipped = next(c for c in overview["cleanings"] if c["date"] == skipped_date.isoformat())
    r = await client.post(f"/api/cleanings/{skipped['id']}/cancel", json={"version": skipped["version"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    async with SessionLocal() as db:
        assert await db.get(RepeatSkipDate, skipped_date) is not None
    overview = (await client.get("/api/schedule")).json()
    assert len(overview["cleanings"]) == 15
    repeat_version = overview["repeat"]["version"]

    # Смена набора дней: удаляются только уборки выпавшей среды недели; сегодняшняя осталась бы
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [w2], "default_executor_id": anna["id"], "version": repeat_version},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    repeat_version = overview["repeat"]["version"]
    assert overview["repeat"]["weekdays"] == [w2]
    assert len(overview["cleanings"]) == 8
    assert all(c["date"] and __import__("datetime").date.fromisoformat(c["date"]).weekday() == w2 for c in overview["cleanings"])
    # Ставим день обратно: создаются новые уборки, но пропущенная дата не возвращается
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [w1, w2], "default_executor_id": anna["id"], "version": repeat_version},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    repeat_version = overview["repeat"]["version"]
    dates = {c["date"] for c in overview["cleanings"]}
    assert len(dates) == 15
    assert skipped_date.isoformat() not in dates
    assert future(1).isoformat() in dates and future(2).isoformat() in dates

    # До 00:05 ежедневное добавление не выполняется
    async with SessionLocal() as db:
        assert await topup_repeat(db, now=at_local(today() + timedelta(days=1), 0, 4)) == 0
    # В 00:05 добавляется дата, ставшая 56-й: сегодня(стало завтра)+56
    boundary = today() + timedelta(days=57)
    assert boundary.weekday() == w1
    async with SessionLocal() as db:
        created = await topup_repeat(db, now=at_local(today() + timedelta(days=1), 0, 5))
        assert created == 1
        row = await db.get(ScheduleSettings, 1)
        assert row.last_topup_date == today() + timedelta(days=1)
    overview = (await client.get("/api/schedule")).json()
    assert boundary.isoformat() in {c["date"] for c in overview["cleanings"]}
    assert len(overview["cleanings"]) == 16

    # Занятая дата следующим повтором пропускается
    next_boundary = today() + timedelta(days=58)
    assert next_boundary.weekday() == w2
    r = await client.post("/api/schedule/one-off", json={"date": next_boundary.isoformat(), "executor_id": None})
    assert r.status_code == 200, r.text
    async with SessionLocal() as db:
        created = await topup_repeat(db, now=at_local(today() + timedelta(days=2), 0, 5))
        assert created == 0
        count = (
            await db.execute(
                select(func.count())
                .select_from(Cleaning)
                .where(Cleaning.origin == "repeat", Cleaning.status == STATUS_PLANNED)
            )
        ).scalar_one()
        # 8(w2)+7(w1)+1(добавленная 56-я)=16 запланированных уборок повтора, занятая дата не продублирована
        assert int(count) == 16
    overview = (await client.get("/api/schedule")).json()
    assert len(overview["cleanings"]) == 17  # 16 повторов + разовая уборка на занятую дату
    one_off = next(c for c in overview["cleanings"] if c["date"] == next_boundary.isoformat())
    assert one_off["origin"] == "one_off"
