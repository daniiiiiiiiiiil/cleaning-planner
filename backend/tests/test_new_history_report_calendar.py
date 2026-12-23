from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from app.core.timeutils import now_utc
from app.db import SessionLocal
from app.models import Cleaning, CleaningItem
from app.services.calendar_sync import event_body
from app.services.jobs import run_tick
from tests.conftest import future, today
from tests.fakes import FakeCalendarGateway, FakeSender
from tests.helpers import login_admin, make_template


async def _add(
    day,
    status: str,
    *,
    at: str = "09:00",
    place: str = "Офис",
    items: list[tuple[str, str, bool]] | None = None,
) -> int:
    hh, mm = at.split(":")
    async with SessionLocal() as db:
        cleaning = Cleaning(
            date=day,
            start_time=time(int(hh), int(mm)),
            place=place,
            status=status,
            origin="one_off",
            version=1,
            calendar_state="synced",
            created_at=now_utc(),
            updated_at=now_utc(),
            completed_at=now_utc() if status == "completed" else None,
            completion_type="manual" if status == "completed" else None,
            cancelled_at=now_utc() if status == "cancelled" else None,
            checklist_created_at=now_utc(),
        )
        db.add(cleaning)
        await db.flush()
        for zone_name, item_name, checked in (items or []):
            db.add(
                CleaningItem(
                    cleaning_id=cleaning.id,
                    zone_name=zone_name,
                    item_name=item_name,
                    zone_position=0,
                    item_position=0,
                    is_checked=checked,
                    checked_by_name="Тестер" if checked else None,
                    checked_at=now_utc() if checked else None,
                    created_at=now_utc(),
                )
            )
        await db.commit()
        return cleaning.id


async def test_history_day_colors_and_multiple_cleanings_list(client):
    await login_admin(client)
    base = today()
    grey_day = base - timedelta(days=10)
    red_day = base - timedelta(days=9)
    yellow_day = base - timedelta(days=8)
    blue_day = base - timedelta(days=7)
    green_day = base - timedelta(days=6)

    await _add(grey_day, "cancelled", at="09:00")
    await _add(grey_day, "cancelled", at="10:00")
    await _add(red_day, "completed", at="09:00", items=[("Кухня", "Стол", True)])
    await _add(red_day, "not_done", at="10:00")

    yellow_first = await _add(
        yellow_day,
        "completed",
        at="09:00",
        place="Кухня",
        items=[
            ("Кухня", "Стол", False),
            ("Кухня", "Холодильник", False),
            ("Зал", "Пол", True),
        ],
    )
    yellow_second = await _add(
        yellow_day,
        "completed",
        at="11:00",
        place="Зал",
        items=[("Зал", "Пол", False)],
    )
    yellow_planned = await _add(yellow_day, "planned", at="12:00")
    await _add(blue_day, "in_progress", at="09:00", items=[("Кухня", "Стол", False)])
    await _add(green_day, "completed", at="09:00", items=[("Кухня", "Стол", True)])

    r = await client.get(f"/api/cleanings?start={(base - timedelta(days=10)).isoformat()}&end={base.isoformat()}")
    assert r.status_code == 200, r.text
    data = r.json()
    colors = {day["date"]: day["color"] for day in data["days"]}
    assert colors[grey_day.isoformat()] == "grey"
    assert colors[red_day.isoformat()] == "red"
    assert colors[yellow_day.isoformat()] == "yellow"
    assert colors[blue_day.isoformat()] == "blue"
    assert colors[green_day.isoformat()] == "green"
    yellow_summary = next(day for day in data["days"] if day["date"] == yellow_day.isoformat())
    assert yellow_summary["count"] == 3
    assert {item["id"] for item in yellow_summary["cleanings"]} == {
        yellow_first,
        yellow_second,
        yellow_planned,
    }
    # items содержит все уборки, а не по одной «предпочтительной» на дату.
    assert len([item for item in data["items"] if item["date"] == yellow_day.isoformat()]) == 3

    r = await client.get(f"/api/days/{yellow_day.isoformat()}")
    assert r.status_code == 200, r.text
    day = r.json()
    assert day["color"] == "yellow" and day["date_label"]
    assert len(day["cleanings"]) == 3
    assert {item["id"] for item in day["cleanings"]} == {yellow_first, yellow_second, yellow_planned}
    assert all("start_time" in c and "place" in c for c in day["cleanings"])


async def test_report_counts_each_cleaning_separately_on_same_day(client):
    await login_admin(client)
    day = today() - timedelta(days=2)
    first = await _add(
        day,
        "completed",
        at="09:00",
        place="Кухня",
        items=[("Кухня", "Стол", False), ("Кухня", "Холодильник", False), ("Зал", "Пол", True)],
    )
    second = await _add(
        day,
        "completed",
        at="11:00",
        place="Зал",
        items=[("Зал", "Пол", False)],
    )

    r = await client.get(f"/api/report?start={day.isoformat()}&end={day.isoformat()}")
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["completed"] == 2 and report["rows"]
    rows = {row["cleaning_id"]: row for row in report["rows"]}
    assert set(rows) == {first, second}
    assert rows[second]["percent"] == 100 and rows[second]["missed_count"] == 1
    assert rows[second]["total_count"] == 1
    assert rows[second]["place"] == "Зал" and rows[second]["start_time"] == "11:00"
    assert rows[second]["missed_items"] == [{"zone_name": "Зал", "item_name": "Пол"}]
    assert rows[first]["percent"] == 67 and rows[first]["missed_count"] == 2
    assert rows[first]["total_count"] == 3
    assert rows[first]["place"] == "Кухня" and rows[first]["start_time"] == "09:00"
    assert {item["item_name"] for item in rows[first]["missed_items"]} == {"Стол", "Холодильник"}
    # Две уборки одного дня дают две отдельные строки, а не одну объединённую.
    assert rows[first]["text"] != rows[second]["text"]
    assert rows[first]["template_name"] == "Основной"
    # Сортировка по убыванию доли пропусков.
    assert [row["cleaning_id"] for row in report["rows"]] == [second, first]


def test_calendar_event_body_uses_start_time_place_and_one_hour():
    day = today() + timedelta(days=1)
    body = event_body(day, time(14, 30), "Зал")
    start = datetime.fromisoformat(body["start"]["dateTime"])
    end = datetime.fromisoformat(body["end"]["dateTime"])
    assert body["summary"] == "Уборка офиса"
    assert body["location"] == "Зал"
    assert start.year == day.year and start.month == day.month and start.day == day.day
    assert start.hour == 14 and start.minute == 30
    assert end - start == timedelta(hours=1)
    assert end.hour == 15 and end.minute == 30


async def test_two_cleanings_same_date_get_two_separate_calendar_events(client):
    await login_admin(client)
    template = await make_template(client, {"Кухня": ["Протереть стол"]})
    day = future(1)
    first = (
        await client.post(
            "/api/schedule/one-off",
            json={
                "date": day.isoformat(),
                "executor_id": None,
                "template_id": template["id"],
                "start_time": "09:00",
                "place": "Кухня",
            },
        )
    ).json()
    second = (
        await client.post(
            "/api/schedule/one-off",
            json={
                "date": day.isoformat(),
                "executor_id": None,
                "template_id": template["id"],
                "start_time": "11:30",
                "place": "Зал",
            },
        )
    ).json()
    gateway = FakeCalendarGateway()
    await run_tick(now=now_utc() + timedelta(seconds=1), sender=FakeSender(), gateway=gateway)
    assert {event_id for event_id, _ in gateway.created} == {
        f"event-{first['id']}",
        f"event-{second['id']}",
    }
    assert gateway.events[f"event-{first['id']}"]["start_time"] == "09:00:00"
    assert gateway.events[f"event-{first['id']}"]["place"] == "Кухня"
    assert gateway.events[f"event-{second['id']}"]["start_time"] == "11:30:00"
    assert gateway.events[f"event-{second['id']}"]["place"] == "Зал"
    async with SessionLocal() as db:
        rows = (await db.execute(select(Cleaning).order_by(Cleaning.id))).scalars().all()
        assert all(row.calendar_state == "synced" and row.calendar_event_id for row in rows)
        assert rows[0].calendar_event_id != rows[1].calendar_event_id
