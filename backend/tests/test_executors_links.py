from __future__ import annotations

import re
from datetime import timedelta

from sqlalchemy import select, update

from app.core.constants import (
    EXECUTOR_LINK_PLACEHOLDER,
    MSG_INVITE_EXPIRED,
    MSG_LINK_REVOKED,
    MSG_NOTHING_TODAY,
)
from app.core.security import hash_token
from app.core.timeutils import day_month, now_utc
from app.db import SessionLocal
from app.models import Executor, ExecutorAccessLink, ExecutorInvitation, Notification
from app.services.access_links import issue_link
from app.services.bot_actions import handle_bot_start, handle_bot_text
from app.services.jobs import run_tick
from tests.conftest import ADMIN_TG_ID, future, new_client, today
from tests.fakes import FakeCalendarGateway, FakeSender
from tests.helpers import create_executor_via_bot, login_admin, make_template


def _sent_link(messages) -> tuple[str, str]:
    for message in reversed(messages):
        match = re.search(r"https://testserver/e/([A-Za-z0-9_-]+)", message.text)
        if match:
            return match.group(1), message.text
    raise AssertionError("В отправленных сообщениях нет ссылки исполнителя")


async def test_executor_registration_link_is_one_time_and_expires(client):
    await login_admin(client)
    r = await client.post("/api/executors/invitations")
    assert r.status_code == 200
    data = r.json()
    assert data["url"].startswith("https://t.me/office_test_bot?start=exec_")
    assert data["ttl_days"] == 7
    raw = data["url"].split("start=exec_", 1)[1]

    async with SessionLocal() as db:
        reply = await handle_bot_start(db, f"exec_{raw}", 900001, 900001)
    assert "Введите имя" in reply

    # Start до ввода имени не расходует приглашение: повторный Start снова просит имя
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, f"exec_{raw}", 900001, 900001)
    assert "Введите имя" in reply

    # Неверное имя не создаёт исполнителя
    async with SessionLocal() as db:
        reply = await handle_bot_text(db, 900001, "А")
    assert reply == "Имя: от 2 до 60 символов"
    async with SessionLocal() as db:
        reply = await handle_bot_text(db, 900001, "  Зарина  ")
    assert "Имя сохранено" in reply

    r = await client.get("/api/executors")
    assert r.status_code == 200
    items = r.json()["items"]
    zarina = next(e for e in items if e["name"] == "Зарина")
    assert zarina["is_revoked"] is False
    async with SessionLocal() as db:
        executor = await db.get(Executor, zarina["id"])
        assert executor.telegram_user_id == 900001
        assert executor.telegram_chat_id == 900001
        invitation = (await db.execute(select(ExecutorInvitation))).scalars().first()
        assert invitation.completed_at is not None and invitation.executor_id == executor.id

    # После успешного ввода имени ссылка действительно одноразовая.
    async with SessionLocal() as db:
        assert await handle_bot_start(db, f"exec_{raw}", 900001, 900001) == MSG_INVITE_EXPIRED

    # Имя исполнителя не повторяется; чужой Telegram с тем же именем получит отказ
    r = await client.post("/api/executors/invitations")
    raw2 = r.json()["url"].split("start=exec_", 1)[1]
    async with SessionLocal() as db:
        await handle_bot_start(db, f"exec_{raw2}", 900002, 900002)
        reply = await handle_bot_text(db, 900002, "зарина")
    assert reply == "Имя: такое имя уже есть среди исполнителей"
    async with SessionLocal() as db:
        reply = await handle_bot_text(db, 900002, "Олег")
    assert "Имя сохранено" in reply
    r = await client.get("/api/executors")
    names = [e["name"] for e in r.json()["items"]]
    assert "Олег" in names and "Зарина" in names

    # Просроченная ссылка приглашения
    r = await client.post("/api/executors/invitations")
    raw3 = r.json()["url"].split("start=exec_", 1)[1]
    async with SessionLocal() as db:
        await db.execute(
            update(ExecutorInvitation)
            .where(ExecutorInvitation.token_hash == hash_token(raw3))
            .values(expires_at=now_utc() - timedelta(seconds=1))
        )
        await db.commit()
    async with SessionLocal() as db:
        reply = await handle_bot_start(db, f"exec_{raw3}", 900003, 900003)
    assert reply == MSG_INVITE_EXPIRED


async def test_executor_link_today_marks_and_completes(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Вымыть холодильник", "Протереть стол"]})
    executor = await create_executor_via_bot(client, "Зарина", 910001)

    r = await client.post(
        "/api/schedule/one-off",
        json={"date": today().isoformat(), "executor_id": executor["id"]},
    )
    assert r.status_code == 200, r.text
    cleaning = r.json()
    assert cleaning["executor"]["name"] == "Зарина"

    async with SessionLocal() as db:
        notes = (
            await db.execute(select(Notification).where(Notification.cleaning_id == cleaning["id"]))
        ).scalars().all()
        kinds = sorted(n.kind for n in notes)
        assert kinds == ["executor_assign_date"], kinds
        assert notes[0].text.startswith(f"Уборка {day_month(today())}.")
        assert "Место: Офис" in notes[0].text
        assert "Время: 09:00" in notes[0].text
        assert "Исполнитель: Зарина" in notes[0].text
        assert "Что сделать:" in notes[0].text and "Вымыть холодильник" in notes[0].text
        assert notes[0].chat_id == 910001
        # В БД нет открытого токена ссылки
        links = (
            await db.execute(select(ExecutorAccessLink).where(ExecutorAccessLink.cleaning_id == cleaning["id"]))
        ).scalars().all()
        assert links == []

    sender = FakeSender()
    cal = FakeCalendarGateway()
    await run_tick(now=now_utc(), sender=sender, gateway=cal)
    # Второй тик идемпотентен: новых сообщений нет
    first_count = len(sender.messages)
    await run_tick(now=now_utc(), sender=sender, gateway=cal)
    assert len(sender.messages) == first_count

    async with SessionLocal() as db:
        notes = (
            await db.execute(select(Notification).where(Notification.cleaning_id == cleaning["id"]))
        ).scalars().all()
    link_messages = [n for n in notes if n.kind == "executor_task_link"]
    assert len(link_messages) == 1
    assert link_messages[0].status == "sent"
    raw_token, sent_text = _sent_link(sender.messages)
    assert "Место: Офис" in sent_text and "Время: 09:00" in sent_text
    assert "Что сделать:" in sent_text and "Протереть стол" in sent_text
    # В outbox хранится только плейсхолдер, а не открытая ссылка
    assert EXECUTOR_LINK_PLACEHOLDER in link_messages[0].text
    assert raw_token not in link_messages[0].text

    async with SessionLocal() as db:
        link = (
            await db.execute(select(ExecutorAccessLink).where(ExecutorAccessLink.cleaning_id == cleaning["id"]))
        ).scalars().one()
        assert link.token_hash == hash_token(raw_token)
        assert raw_token not in link.token_hash
        # Сырой токен не хранится ни в одной колонке ссылки
        assert all(raw_token not in str(value) for value in (link.token_hash, str(link.id), str(link.executor_id)))

    async with new_client() as public:
        r = await public.get(f"/api/public/executor-link/{raw_token}")
        assert r.status_code == 200, r.text
        view = r.json()
        assert view["state"] == "checklist"
        assert view["can_edit"] is True and view["can_complete"] is True
        item = view["items"][0]
        other = view["items"][1]

        # Отметка подписывается именем исполнителя
        r = await public.patch(
            f"/api/public/executor-link/{raw_token}/items/{item['id']}",
            json={"checked": True, "version": item["version"]},
        )
        assert r.status_code == 200, r.text
        view = r.json()
        item = next(i for i in view["items"] if i["id"] == item["id"])
        assert item["is_checked"] is True
        assert item["checked_by_name"] == "Зарина"
        assert item["checked_label"].startswith("Зарина, ")
        assert view["status"] == "in_progress"

        r = await public.patch(
            f"/api/public/executor-link/{raw_token}/items/{other['id']}",
            json={"comment": "полка занята, не разобрали", "version": other["version"]},
        )
        assert r.status_code == 200, r.text
        view = r.json()

        # Завершение через персональную ссылку
        r = await public.post(
            f"/api/public/executor-link/{raw_token}/complete", json={"version": view["version"]}
        )
        assert r.status_code == 200, r.text
        done = r.json()
        assert done["status"] == "completed"
        assert done["completion_type"] == "manual"
        assert done["can_edit"] is False and done["can_complete"] is False

        # Чек-лист после завершения только для чтения
        r = await public.patch(
            f"/api/public/executor-link/{raw_token}/items/{item['id']}",
            json={"checked": False, "version": item["version"]},
        )
        assert r.status_code == 409

        # Ссылка на сегодня в «другой день» не показывается этой же ссылкой:
        # возьмём отдельную назначенную уборку и выпустим ссылку на неё
        r = await client.post(
            "/api/schedule/one-off",
            json={"date": future(1).isoformat(), "executor_id": executor["id"]},
        )
        future_cleaning = r.json()
        async with SessionLocal() as db:
            future_token = (await issue_link(db, future_cleaning["id"], executor["id"])).rsplit("/", 1)[-1]
            await db.commit()
        r = await public.get(f"/api/public/executor-link/{future_token}")
        assert r.status_code == 200
        state = r.json()
        assert state["state"] == "message"
        assert state["message"] == f"{MSG_NOTHING_TODAY} Ближайшая — {day_month(future(1))}"

        # Неизвестный/отозванный токен
        r = await public.get("/api/public/executor-link/unknown-token")
        assert r.json() == {"state": "revoked", "message": MSG_LINK_REVOKED}


async def test_cancel_today_shows_exact_message_and_old_link_after_move_revoked(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    executor = await create_executor_via_bot(client, "Олег", 920001)
    r = await client.post(
        "/api/schedule/one-off",
        json={"date": today().isoformat(), "executor_id": executor["id"]},
    )
    cleaning = r.json()
    sender = FakeSender()
    cal = FakeCalendarGateway()
    await run_tick(now=now_utc(), sender=sender, gateway=cal)
    async with SessionLocal() as db:
        notes = (await db.execute(select(Notification).where(Notification.cleaning_id == cleaning["id"]))).scalars().all()
        link_note = next(n for n in notes if n.kind == "executor_task_link")
    raw, _ = _sent_link(sender.messages)

    # Отмена сегодняшней запланированной уборки без отметок разрешена
    detail = (await client.get(f"/api/cleanings/{cleaning['id']}")).json()
    r = await client.post(f"/api/cleanings/{cleaning['id']}/cancel", json={"version": detail["version"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    async with new_client() as public:
        r = await public.get(f"/api/public/executor-link/{raw}")
        assert r.json() == {"state": "cancelled", "message": "Уборка на сегодня отменена"}
        # запись по ссылке запрещена
        r = await public.patch(
            f"/api/public/executor-link/{raw}/items/{detail['items'][0]['id']}",
            json={"checked": True, "version": detail["items"][0]["version"]},
        )
        assert r.status_code == 409

    sender2 = FakeSender()
    await run_tick(now=now_utc(), sender=sender2, gateway=cal)
    async with SessionLocal() as db:
        notes = (await db.execute(select(Notification).where(Notification.cleaning_id == cleaning["id"]))).scalars().all()
        cancel_notes = [n for n in notes if n.kind == "executor_cancel"]
        assert len(cancel_notes) == 1
        assert cancel_notes[0].text == f"Уборка {day_month(today())} отменена"
        assert cancel_notes[0].status == "sent"

    # Перенос: прежняя ссылка перестаёт действовать
    r = await client.post(
        "/api/schedule/one-off",
        json={"date": future(2).isoformat(), "executor_id": executor["id"]},
    )
    moved = r.json()
    async with SessionLocal() as db:
        old_token = (await issue_link(db, moved["id"], executor["id"])).rsplit("/", 1)[-1]
        await db.commit()
    r = await client.post(
        f"/api/cleanings/{moved['id']}/move",
        json={"date": future(3).isoformat(), "version": moved["version"]},
    )
    assert r.status_code == 200, r.text
    async with new_client() as public:
        r = await public.get(f"/api/public/executor-link/{old_token}")
        assert r.json()["state"] == "revoked"
        assert r.json()["message"] == MSG_LINK_REVOKED


async def test_revoke_and_reissue_executor_access(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    executor = await create_executor_via_bot(client, "Марина", 930001)
    r = await client.post(
        "/api/schedule/one-off",
        json={"date": today().isoformat(), "executor_id": executor["id"]},
    )
    cleaning = r.json()
    # Отметка исполнителя до отзыва
    sender = FakeSender()
    cal = FakeCalendarGateway()
    await run_tick(now=now_utc(), sender=sender, gateway=cal)
    async with SessionLocal() as db:
        link_note = (
            await db.execute(
                select(Notification).where(
                    Notification.cleaning_id == cleaning["id"], Notification.kind == "executor_task_link"
                )
            )
        ).scalar_one()
    old_raw, _ = _sent_link(sender.messages)
    async with new_client() as public:
        view = (await public.get(f"/api/public/executor-link/{old_raw}")).json()
        item = view["items"][0]
        r = await public.patch(
            f"/api/public/executor-link/{old_raw}/items/{item['id']}",
            json={"checked": True, "version": item["version"]},
        )
        assert r.status_code == 200

    r = await client.post(f"/api/executors/{executor['id']}/revoke", json={"version": executor["version"]})
    assert r.status_code == 200, r.text
    assert r.json()["is_revoked"] is True
    r = await client.get("/api/executors")
    row = next(e for e in r.json()["items"] if e["id"] == executor["id"])
    assert row["is_revoked"] is True
    # Отозванного нельзя выбрать для новой уборки
    r = await client.post(
        "/api/schedule/one-off",
        json={"date": future(1).isoformat(), "executor_id": executor["id"]},
    )
    assert r.status_code == 422
    async with new_client() as public:
        r = await public.get(f"/api/public/executor-link/{old_raw}")
        assert r.status_code == 200 and r.json()["state"] == "revoked"
    # Прежняя отметка сохраняет имя
    detail = (await client.get(f"/api/cleanings/{cleaning['id']}")).json()
    checked = next(i for i in detail["items"] if i["is_checked"])
    assert checked["checked_by_name"] == "Марина"

    # Выдаём новую ссылку: доступ возвращён, новые ссылки на назначенные уборки отправлены
    row = next(e for e in (await client.get("/api/executors")).json()["items"] if e["id"] == executor["id"])
    r = await client.post(f"/api/executors/{executor['id']}/reissue", json={"version": row["version"]})
    assert r.status_code == 200, r.text
    reissued = r.json()
    assert reissued["is_revoked"] is False
    assert reissued["links_sent"] == 1
    async with SessionLocal() as db:
        reissue_note = (
            await db.execute(
                select(Notification).where(
                    Notification.cleaning_id == cleaning["id"], Notification.kind == "executor_reissue"
                )
            )
        ).scalar_one()
    assert EXECUTOR_LINK_PLACEHOLDER in reissue_note.text
    assert old_raw not in reissue_note.text and "https://testserver/e/" not in reissue_note.text
    sender2 = FakeSender()
    await run_tick(now=now_utc(), sender=sender2, gateway=cal)
    async with SessionLocal() as db:
        reissue_note = await db.get(Notification, reissue_note.id)
        assert reissue_note.status == "sent"
    # Новый токен открывает сегодняшний чек-лист; старый отозван
    new_raw, reissued_text = _sent_link(sender2.messages)
    assert "Что сделать:" in reissued_text and "Протереть стол" in reissued_text
    async with new_client() as public:
        view = (await public.get(f"/api/public/executor-link/{new_raw}")).json()
        assert view["state"] == "checklist"
        assert view["items"][0]["is_checked"] is True
        old_view = (await public.get(f"/api/public/executor-link/{old_raw}")).json()
        assert old_view["state"] == "revoked"
