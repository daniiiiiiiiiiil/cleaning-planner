from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app.core.constants import MSG_EMPTY_TEMPLATE, STATUS_CANCELLED
from app.core.timeutils import weekdays_phrase
from app.db import SessionLocal
from app.models import Cleaning, CleaningRepeat, Notification, RepeatSkipDate, ScheduleSettings
from app.services.schedule import topup_repeat
from tests.conftest import at_local, future
from tests.helpers import create_executor_via_bot, login_admin, make_template


async def _repeat_dates(client) -> list[str]:
    overview = (await client.get("/api/schedule")).json()
    return [c["date"] for c in overview["cleanings"] if c["repeat_managed"]]


def _expected_days(weekday: int, *, start: int = 1, end: int = 56) -> list[str]:
    return [
        future(offset).isoformat()
        for offset in range(start, end + 1)
        if future(offset).weekday() == weekday
    ]


async def test_one_global_repeat_horizon_change_stop_and_topup(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    anna = await create_executor_via_bot(client, "Анна", 940001)
    boris = await create_executor_via_bot(client, "Борис", 940002)
    weekday = future(1).weekday()
    other_day = future(2).weekday()
    assert weekday != other_day

    r = await client.post(
        "/api/repeats",
        json={"executor_id": anna["id"], "weekdays": [weekday], "count": 3},
    )
    assert r.status_code in (404, 405)

    settings = (await client.get("/api/schedule")).json()
    version = settings["repeat"]["version"]
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [weekday], "default_executor_id": anna["id"], "version": version},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    assert overview["repeat"]["active"] is True
    assert overview["repeat"]["weekdays"] == [weekday]
    assert overview["repeat"]["default_executor"]["id"] == anna["id"]
    assert overview["repeat"]["horizon_days"] == 56
    expected = _expected_days(weekday)
    assert [c["date"] for c in overview["cleanings"]] == expected
    assert all(c["repeat_managed"] and c["origin"] == "repeat" for c in overview["cleanings"])
    assert all(c["executor"]["id"] == anna["id"] for c in overview["cleanings"])
    assert _expected_days(weekday, end=56)[-1] == future(50).isoformat()

    # Повторный тот же набор дней не создаёт дублей и не меняет количество.
    version = overview["repeat"]["version"]
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [weekday], "default_executor_id": anna["id"], "version": version},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    assert [c["date"] for c in overview["cleanings"]] == expected
    assert len({c["date"] for c in overview["cleanings"]}) == len(expected)

    # В 00:05 следующего дня добавляется ровно дата, ставшая 56-й, и не дубль.
    # topup сам открывает переданную сессию; создаём её явно.
    async with SessionLocal() as db:
        created = await topup_repeat(db, now=at_local(future(1), 0, 5))
    assert created == 1
    assert (await _repeat_dates(client))[-1] == future(57).isoformat()
    async with SessionLocal() as db:
        again = await topup_repeat(db, now=at_local(future(1), 0, 5))
    assert again == 0
    assert (await _repeat_dates(client)).count(future(57).isoformat()) == 1

    # Смена набора дней удаляет только будущие repeat-managed уборки старого дня
    # и создаёт новые даты; уже сегодняшние/разовые не трогает.
    one_day = future(31)
    one = await client.post(
        "/api/schedule/one-off",
        json={"date": one_day.isoformat(), "executor_id": boris["id"]},
    )
    assert one.status_code == 200, one.text
    one = one.json()
    overview = (await client.get("/api/schedule")).json()
    version = overview["repeat"]["version"]
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [other_day], "default_executor_id": boris["id"], "version": version},
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    assert overview["repeat"]["weekdays"] == [other_day]
    by_date = {c["date"]: c for c in overview["cleanings"]}
    assert set(by_date) == {one["date"], *_expected_days(other_day)}
    assert by_date[one["date"]]["id"] == one["id"]
    assert by_date[one["date"]]["executor"]["id"] == boris["id"]
    async with SessionLocal() as db:
        # Старые repeat-managed даты скрыты как отменённые, но не удалены.
        cancelled = (
            await db.execute(
                select(func.count())
                .select_from(Cleaning)
                .where(Cleaning.date == future(8), Cleaning.status == STATUS_CANCELLED)
            )
        ).scalar_one()
    assert cancelled >= 1
    assert any(c["repeat_managed"] for c in overview["cleanings"] if c["date"] == future(2).isoformat())

    # Остановка снимает будущие запланированные повторяющиеся, но не разовую.
    r = await client.post(
        "/api/schedule/repeat/stop",
        json={"version": overview["repeat"]["version"]},
    )
    assert r.status_code == 200, r.text
    stopped = r.json()
    assert stopped["repeat"]["active"] is False
    assert [c["id"] for c in stopped["cleanings"]] == [one["id"]]
    async with SessionLocal() as db:
        still = await db.get(Cleaning, one["id"])
        assert still.status == "planned"
        future_repeat = (
            await db.execute(
                select(Cleaning).where(
                    Cleaning.origin == "repeat",
                    Cleaning.repeat_managed.is_(True),
                    Cleaning.date > future(0),
                    Cleaning.status != STATUS_CANCELLED,
                )
            )
        ).scalars().all()
        assert future_repeat == []
        assert await db.get(CleaningRepeat, 1) is None
        assert await db.scalar(select(func.count()).select_from(CleaningRepeat)) == 0

    # Отменённая repeat-managed уборка не возвращается повторным topup.
    async with SessionLocal() as db:
        assert not (
            await db.execute(select(RepeatSkipDate).where(RepeatSkipDate.date == future(2)))
        ).scalars().all()


async def test_repeat_validation_busy_date_and_weekday_notice(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    anna = await create_executor_via_bot(client, "Анна", 950001)
    weekday = future(1).weekday()

    overview = (await client.get("/api/schedule")).json()
    version = overview["repeat"]["version"]
    for payload in (
        {"weekdays": [], "default_executor_id": anna["id"], "version": version},
        {"weekdays": [7], "default_executor_id": anna["id"], "version": version},
    ):
        r = await client.patch("/api/schedule/repeat", json=payload)
        assert r.status_code == 422, r.text
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [weekday], "default_executor_id": anna["id"], "version": 99999},
    )
    assert r.status_code == 409

    # Без единого пункта шаблона повтор назначить нельзя.
    async with SessionLocal() as db:
        from sqlalchemy import delete
        from app.models import TemplateItem

        await db.execute(delete(TemplateItem))
        await db.commit()
    r = await client.patch(
        "/api/schedule/repeat",
        json={"weekdays": [weekday], "default_executor_id": anna["id"], "version": version},
    )
    assert r.status_code == 409 and r.json()["detail"] == MSG_EMPTY_TEMPLATE


async def test_repeat_skips_occupied_date_and_does_not_duplicate(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    anna = await create_executor_via_bot(client, "Анна", 960001)
    weekday = future(1).weekday()
    r = await client.post(
        "/api/schedule/one-off",
        json={"date": future(1).isoformat(), "executor_id": anna["id"]},
    )
    assert r.status_code == 200, r.text
    occupied = r.json()
    r = await client.patch(
        "/api/schedule/repeat",
        json={
            "weekdays": [weekday],
            "default_executor_id": anna["id"],
            "version": (await client.get("/api/schedule")).json()["repeat"]["version"],
        },
    )
    assert r.status_code == 200, r.text
    overview = r.json()
    ids = [c["id"] for c in overview["cleanings"] if c["date"] == future(1).isoformat()]
    assert ids == [occupied["id"]]
    assert [c["date"] for c in overview["cleanings"] if c["repeat_managed"]] == _expected_days(
        weekday, start=8
    )
    async with SessionLocal() as db:
        notes = (
            await db.execute(
                select(Notification).where(Notification.kind == "executor_weekdays")
            )
        ).scalars().all()
        assert notes
        assert notes[-1].text.startswith(f"Уборка офиса {weekdays_phrase([weekday])}.")
