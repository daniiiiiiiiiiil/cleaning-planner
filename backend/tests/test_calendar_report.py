from __future__ import annotations

from datetime import timedelta

from app.core.timeutils import day_month, local_dt_utc, now_utc
from app.db import SessionLocal
from app.models import Cleaning, CleaningItem
from app.services.calendar_sync import sync_pending_calendar
from tests.conftest import future, today
from tests.fakes import FakeCalendarGateway
from tests.helpers import login_admin, make_template


async def test_calendar_create_update_delete_and_manual_loss(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    r = await client.post("/api/schedule/one-off", json={"date": future(2).isoformat(), "executor_id": None})
    c = r.json()
    assert c["calendar_state"] == "unsynced"
    cal = FakeCalendarGateway()
    base = now_utc() + timedelta(seconds=2)
    async with SessionLocal() as db:
        assert await sync_pending_calendar(db, cal, now=base) == 1
        row = await db.get(Cleaning, c["id"])
        assert row.calendar_state == "synced" and row.calendar_event_id == cal.created[0][0]
    assert cal.created == [(f"event-{c['id']}", future(2).isoformat())]
    detail = (await client.get(f"/api/cleanings/{c['id']}")).json()
    assert detail["calendar_label"] == "В календаре"
    assert detail["status"] == "planned"

    # Перенос меняет дату того же события
    r = await client.post(
        f"/api/cleanings/{c['id']}/move", json={"date": future(3).isoformat(), "version": c["version"]}
    )
    moved = r.json()
    assert moved["calendar_state"] == "unsynced"
    async with SessionLocal() as db:
        assert await sync_pending_calendar(db, cal, now=base + timedelta(seconds=5)) == 1
    assert cal.updated == [(f"event-{c['id']}", future(3).isoformat())]
    assert len(cal.created) == 1  # нового события не создали

    # Отмена удаляет событие
    r = await client.post(f"/api/cleanings/{c['id']}/cancel", json={"version": moved["version"]})
    assert r.status_code == 200
    async with SessionLocal() as db:
        assert await sync_pending_calendar(db, cal, now=base + timedelta(seconds=10)) == 1
        row = await db.get(Cleaning, c["id"])
        assert row.calendar_event_id is None and row.calendar_state == "synced"
    assert cal.deleted == [f"event-{c['id']}"] and cal.events == {}
    assert (await client.get(f"/api/cleanings/{c['id']}")).json()["calendar_label"] == "В календаре"

    # Недоступность: пометка «Не синхронизировано» и повтор через 10 минут
    r = await client.post("/api/schedule/one-off", json={"date": future(4).isoformat(), "executor_id": None})
    c2 = r.json()
    fail_now = base + timedelta(seconds=30)
    cal.fail_next = RuntimeError("Google Calendar временно недоступен")
    async with SessionLocal() as db:
        assert await sync_pending_calendar(db, cal, now=fail_now) == 0
        row = await db.get(Cleaning, c2["id"])
        assert row.calendar_state == "unsynced"
        assert row.calendar_next_retry_at == fail_now + timedelta(minutes=10)
        assert "недоступен" in row.calendar_last_error
    assert (await client.get(f"/api/cleanings/{c2['id']}")).json()["calendar_label"] == "Не синхронизировано"
    created_before = len(cal.created)
    async with SessionLocal() as db:
        assert await sync_pending_calendar(db, cal, now=fail_now + timedelta(minutes=9)) == 0
        assert len(cal.created) == created_before  # до срока повтора попытки нет
        assert await sync_pending_calendar(db, cal, now=fail_now + timedelta(minutes=10)) == 1
        row = await db.get(Cleaning, c2["id"])
        assert row.calendar_state == "synced"
        event2 = row.calendar_event_id
    # событие существует, но его удалили вручную — не восстанавливаем
    cal.missing.add(event2)
    detail = (await client.get(f"/api/cleanings/{c2['id']}")).json()
    r = await client.post(
        f"/api/cleanings/{c2['id']}/move", json={"date": future(5).isoformat(), "version": detail["version"]}
    )
    c2_moved = r.json()
    async with SessionLocal() as db:
        await sync_pending_calendar(db, cal, now=fail_now + timedelta(minutes=20))
        row = await db.get(Cleaning, c2["id"])
        assert row.calendar_lost is True
        assert row.calendar_event_id is None and row.calendar_state == "synced"
    count_after_loss = len(cal.created)
    # Последующий перенос не создаёт событие заново
    r = await client.post(
        f"/api/cleanings/{c2['id']}/move", json={"date": future(6).isoformat(), "version": c2_moved["version"]}
    )
    assert r.status_code == 200
    async with SessionLocal() as db:
        await sync_pending_calendar(db, cal, now=fail_now + timedelta(minutes=40))
    assert len(cal.created) == count_after_loss
    row = None
    async with SessionLocal() as db:
        row = await db.get(Cleaning, c2["id"])
    assert row.calendar_state == "synced" and row.calendar_event_id is None

    # Интеграция не настроена — та же пометка и повтор каждые 10 минут
    r = await client.post("/api/schedule/one-off", json={"date": future(7).isoformat(), "executor_id": None})
    c3 = r.json()
    async with SessionLocal() as db:
        assert await sync_pending_calendar(db, None, now=fail_now + timedelta(minutes=50)) == 0
        row = await db.get(Cleaning, c3["id"])
        assert row.calendar_state == "unsynced"
        assert row.calendar_next_retry_at == fail_now + timedelta(minutes=60)


async def _add_cleaning(day, status: str, items: list[tuple[str, str, bool]]) -> int:
    async with SessionLocal() as db:
        c = Cleaning(
            date=day,
            status=status,
            origin="one_off",
            version=1,
            calendar_state="synced",
            created_at=now_utc(),
            updated_at=now_utc(),
            completed_at=now_utc() if status == "completed" else None,
            completion_type="manual" if status == "completed" else None,
            cancelled_at=now_utc() if status == "cancelled" else None,
        )
        db.add(c)
        await db.flush()
        zone_positions: dict[str, int] = {}
        item_positions: dict[str, int] = {}
        for zone, name, checked in items:
            if zone not in zone_positions:
                zone_positions[zone] = len(zone_positions)
                item_positions[zone] = 0
            db.add(
                CleaningItem(
                    cleaning_id=c.id,
                    zone_name=zone,
                    item_name=name,
                    zone_position=zone_positions[zone],
                    item_position=item_positions[zone],
                    is_checked=checked,
                    checked_by_name="Тестер" if checked else None,
                    checked_at=now_utc() if checked else None,
                    created_at=now_utc(),
                )
            )
            item_positions[zone] += 1
        await db.commit()
        return c.id


async def test_report_counts_shares_rounding_sort_and_renamed_item(client):
    await login_admin(client)
    base = today()
    await _add_cleaning(
        base - timedelta(days=5),
        "completed",
        [
            ("Кухня", "Вымыть холодильник", False),
            ("Кухня", "Протереть стол", True),
            ("Зал", "Пропылесосить", False),
        ],
    )
    await _add_cleaning(
        base - timedelta(days=4),
        "completed",
        [
            ("Кухня", "Вымыть холодильник", False),
            ("Кухня", "Протереть стол", True),
            ("Зал", "Пропылесосить", True),
        ],
    )
    await _add_cleaning(
        base - timedelta(days=3),
        "completed",
        [
            ("Кухня", "Вымыть холодильник", True),
            ("Кухня", "Протереть стол", False),
            ("Кухня", "Вымыть холодильник старый", False),
        ],
    )
    await _add_cleaning(base - timedelta(days=2), "not_done", [])
    await _add_cleaning(base - timedelta(days=1), "cancelled", [])
    await _add_cleaning(base, "planned", [])

    r = await client.get("/api/report")
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["start"] == (base - timedelta(days=29)).isoformat()
    assert report["end"] == base.isoformat()
    assert report["days"] == 30
    assert report["completed"] == 3 and report["not_done"] == 1 and report["cancelled"] == 1
    # Отчёт учитывает каждую уборку отдельно, а не суммирует пункты разных уборок.
    assert [(row["date"], row["percent"], row["missed_count"], row["total_count"]) for row in report["rows"]] == [
        ((base - timedelta(days=5)).isoformat(), 67, 2, 3),
        ((base - timedelta(days=3)).isoformat(), 67, 2, 3),
        ((base - timedelta(days=4)).isoformat(), 33, 1, 3),
    ]
    by_date = {row["date"]: row for row in report["rows"]}
    assert by_date[(base - timedelta(days=5)).isoformat()]["missed_items"] == [
        {"zone_name": "Кухня", "item_name": "Вымыть холодильник"},
        {"zone_name": "Зал", "item_name": "Пропылесосить"},
    ]
    # Переименованный пункт остаётся отдельной позицией внутри своей уборки.
    renamed_missed = {
        item["item_name"] for item in by_date[(base - timedelta(days=3)).isoformat()]["missed_items"]
    }
    assert "Вымыть холодильник старый" in renamed_missed
    assert all("cleaning_id" in row and "place" in row and "start_time" in row for row in report["rows"])

    # Произвольный период
    r = await client.get(
        f"/api/report?start={(base - timedelta(days=5)).isoformat()}&end={(base - timedelta(days=4)).isoformat()}"
    )
    short = r.json()
    assert short["days"] == 2 and short["completed"] == 2 and short["not_done"] == 0 and short["cancelled"] == 0
    assert [(row["date"], row["percent"], row["missed_count"], row["total_count"]) for row in short["rows"]] == [
        ((base - timedelta(days=5)).isoformat(), 67, 2, 3),
        ((base - timedelta(days=4)).isoformat(), 33, 1, 3),
    ]

    # Пустой период без завершённых уборок
    r = await client.get(
        f"/api/report?start={(base + timedelta(days=1)).isoformat()}&end={(base + timedelta(days=5)).isoformat()}"
    )
    empty = r.json()
    assert empty["completed"] == 0 and empty["rows"] == []

    # Ограничения периода 1–366 дней
    r = await client.get(
        f"/api/report?start={base.isoformat()}&end={(base - timedelta(days=1)).isoformat()}"
    )
    assert r.status_code == 422
    assert r.json()["detail"] == "Период отчёта: от 1 до 366 дней"
    r = await client.get(
        f"/api/report?start={(base - timedelta(days=366)).isoformat()}&end={base.isoformat()}"
    )
    assert r.status_code == 422
    r = await client.get(
        f"/api/report?start={(base - timedelta(days=365)).isoformat()}&end={base.isoformat()}"
    )
    assert r.status_code == 200 and r.json()["days"] == 366
