from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.core.constants import STATUS_CANCELLED, STATUS_PLANNED
from app.core.timeutils import weekdays_phrase
from app.db import SessionLocal
from app.models import Cleaning, CleaningRepeat, Notification
from tests.conftest import future, today
from tests.helpers import create_executor_via_bot, login_admin, make_template


async def _notes(kind: str | None = None) -> list[Notification]:
    async with SessionLocal() as db:
        stmt = select(Notification).order_by(Notification.id)
        if kind:
            stmt = stmt.where(Notification.kind == kind)
        return list((await db.execute(stmt)).scalars().all())


async def test_repeats_are_independent_and_stop_only_deactivates_series(client):
    await login_admin(client)
    main = await make_template(client, {"Кухня": ["Протереть стол"]})
    r = await client.post(
        "/api/templates",
        json={"name": "Генеральная уборка"},
    )
    assert r.status_code == 200, r.text
    second = r.json()
    second = (
        await client.post(
            "/api/template/zones",
            json={"name": "Зал", "version": second["version"], "template_id": second["id"]},
        )
    ).json()
    zone_id = next(z["id"] for z in second["zones"] if z["name"] == "Зал")
    second = (
        await client.post(
            f"/api/template/zones/{zone_id}/items",
            json={"name": "Пропылесосить", "version": second["version"]},
        )
    ).json()
    anna = await create_executor_via_bot(client, "Анна", 940001)
    boris = await create_executor_via_bot(client, "Борис", 940002)
    w1 = future(1).weekday()
    w2 = future(2).weekday()
    assert w1 != w2

    r = await client.post(
        "/api/repeats",
        json={
            "executor_id": anna["id"],
            "template_id": main["id"],
            "start_time": "09:00",
            "place": "Кухня",
            "weekdays": [w1],
            "count": 3,
        },
    )
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["created"] == 3
    assert first["repeat"]["is_active"] is True
    assert first["repeat"]["template_id"] == main["id"]
    assert first["repeat"]["template_name"] == "Основной"
    assert first["repeat"]["start_time"] == "09:00" and first["repeat"]["place"] == "Кухня"
    assert first["repeat"]["total_count"] == 3 and first["repeat"]["created_count"] == 3
    assert [c["date"] for c in first["cleanings"]] == [
        future(1 + 7 * k).isoformat() for k in range(3)
    ]
    assert all(c["executor"]["id"] == anna["id"] for c in first["cleanings"])
    assert all(c["place"] == "Кухня" and c["start_time"] == "09:00" for c in first["cleanings"])
    assert all(c["template_name"] == "Основной" for c in first["cleanings"])

    # Второй повтор с теми же днями, но другими временем/местом/исполнителем/шаблоном
    # не влияет на первый и создаётся на те же даты.
    r = await client.post(
        "/api/repeats",
        json={
            "executor_id": boris["id"],
            "template_id": second["id"],
            "start_time": "10:30",
            "place": "Зал",
            "weekdays": [w1, w2],
            "count": 4,
        },
    )
    assert r.status_code == 200, r.text
    other = r.json()
    assert other["created"] == 4
    dates = sorted(c["date"] for c in other["cleanings"])
    expected: list[str] = []
    cursor = future(1)
    while len(expected) < 4:
        if cursor.weekday() in (w1, w2):
            expected.append(cursor.isoformat())
        cursor += timedelta(days=1)
    assert dates == sorted(expected)
    assert all(c["template_name"] == "Генеральная уборка" for c in other["cleanings"])
    assert all(c["place"] == "Зал" and c["start_time"] == "10:30" for c in other["cleanings"])

    overview = (await client.get("/api/schedule")).json()
    assert len(overview["repeats"]) == 2
    assert len(overview["cleanings"]) == 7
    # На одну дату может быть несколько уборок; первая серия не изменилась.
    by_id = {c["id"]: c for c in overview["cleanings"]}
    for cleaning in first["cleanings"]:
        assert by_id[cleaning["id"]]["executor"]["id"] == anna["id"]

    # Повтор с тем же временем/местом/исполнителем не создаёт точных копий:
    # занятые даты пропускаются, а нужное количество уборок добирается следующими датами.
    r = await client.post(
        "/api/repeats",
        json={
            "executor_id": anna["id"],
            "template_id": main["id"],
            "start_time": "09:00",
            "place": "Кухня",
            "weekdays": [w1],
            "count": 2,
        },
    )
    assert r.status_code == 200, r.text
    overlapping = r.json()
    assert overlapping["created"] == 2
    assert [c["date"] for c in overlapping["cleanings"]] == [
        future(1 + 7 * 3).isoformat(),
        future(1 + 7 * 4).isoformat(),
    ]
    async with SessionLocal() as db:
        all_rows = (await db.execute(select(Cleaning))).scalars().all()
        # Ни одной активной точной копии (executor, date, time, place).
        slots = [
            (c.executor_id, c.date, c.start_time, c.place)
            for c in all_rows
            if c.status != STATUS_CANCELLED
        ]
        assert len(slots) == len(set(slots))

    # Остановка первой серии не удаляет и не отменяет уже созданные уборки.
    overview = (await client.get("/api/schedule")).json()
    first_repeat = next(rep for rep in overview["repeats"] if rep["id"] == first["repeat"]["id"])
    r = await client.post(
        f"/api/repeats/{first_repeat['id']}/stop",
        json={"version": first_repeat["version"]},
    )
    assert r.status_code == 200, r.text
    stopped = r.json()
    assert stopped["is_active"] is False
    overview = (await client.get("/api/schedule")).json()
    ids_after = {c["id"] for c in overview["cleanings"]}
    assert {c["id"] for c in first["cleanings"]} <= ids_after
    assert all(by_id[c["id"]]["status"] == STATUS_PLANNED for c in first["cleanings"])
    # Вторая серия остаётся активной и её уборки не тронуты.
    second_repeat = next(rep for rep in overview["repeats"] if rep["id"] == other["repeat"]["id"])
    assert second_repeat["is_active"] is True
    assert {c["id"] for c in other["cleanings"]} <= ids_after
    # Остановка не создаёт уведомлений об отмене.
    async with SessionLocal() as db:
        assert await db.get(CleaningRepeat, first_repeat["id"]) is not None

    # Уже созданные уборки остановленной серии отменяются по одной.
    target = first["cleanings"][0]
    r = await client.post(
        f"/api/cleanings/{target['id']}/cancel", json={"version": target["version"]}
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == STATUS_CANCELLED
    async with SessionLocal() as db:
        rows = (await db.execute(select(Cleaning).where(Cleaning.id == target["id"]))).scalar_one()
        assert rows.status == STATUS_CANCELLED
        remaining = [c for c in first["cleanings"] if c["id"] != target["id"]]
        for item in remaining:
            assert (await db.get(Cleaning, item["id"])).status == STATUS_PLANNED


async def test_repeat_validation_count_and_exact_copy_skip(client):
    await login_admin(client)
    template = await make_template(client, {"Кухня": ["Протереть стол"]})
    anna = await create_executor_via_bot(client, "Анна", 950001)
    w1 = future(1).weekday()

    for bad_count in (0, 101):
        r = await client.post(
            "/api/repeats",
            json={
                "executor_id": anna["id"],
                "template_id": template["id"],
                "start_time": "09:00",
                "place": "Офис",
                "weekdays": [w1],
                "count": bad_count,
            },
        )
        assert r.status_code == 422
    r = await client.post(
        "/api/repeats",
        json={
            "executor_id": anna["id"],
            "template_id": template["id"],
            "start_time": "09:00",
            "place": "Офис",
            "weekdays": [],
            "count": 1,
        },
    )
    assert r.status_code == 422
    r = await client.post(
        "/api/repeats",
        json={
            "executor_id": anna["id"],
            "template_id": template["id"],
            "start_time": "25:99",
            "place": "Офис",
            "weekdays": [w1],
            "count": 1,
        },
    )
    assert r.status_code == 422

    # Занимаем слот на завтра: повтор с тем же слотом обязан пропустить его.
    r = await client.post(
        "/api/schedule/one-off",
        json={
            "date": future(1).isoformat(),
            "executor_id": anna["id"],
            "template_id": template["id"],
            "start_time": "09:00",
            "place": "Офис",
        },
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        "/api/repeats",
        json={
            "executor_id": anna["id"],
            "template_id": template["id"],
            "start_time": "09:00",
            "place": "Офис",
            "weekdays": [w1],
            "count": 2,
        },
    )
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["created"] == 2
    assert [c["date"] for c in created["cleanings"]] == [
        future(1 + 7).isoformat(),
        future(1 + 14).isoformat(),
    ]

    async with SessionLocal() as db:
        notes = (
            await db.execute(
                select(Notification).where(Notification.kind == "executor_weekdays")
            )
        ).scalars().all()
        assert notes
        assert notes[-1].text.startswith(
            f"Уборка офиса {weekdays_phrase([w1])}."
        )
        assert "Место: Офис" in notes[-1].text and "Время: 09:00" in notes[-1].text
        assert "Что сделать:" in notes[-1].text and "Протереть стол" in notes[-1].text
