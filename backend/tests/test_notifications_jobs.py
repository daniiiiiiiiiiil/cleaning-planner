from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.core.constants import (
    DEFAULT_REMINDER_TEXT,
    KIND_EXECUTOR_ASSIGN_DATE,
    KIND_STAFF_CANCEL,
    KIND_STAFF_MOVE,
    KIND_STAFF_REMINDER,
)
from app.core.timeutils import day_month, local_dt_utc, now_utc
from app.db import SessionLocal
from app.models import Cleaning, Notification, ReminderSettings
from app.services.jobs import send_due_staff_reminders
from app.services.notifications import dispatch_pending_notifications
from tests.conftest import ADMIN_TG_ID, future, today
from tests.fakes import FakeSender
from tests.helpers import (
    add_staff,
    connect_bot_direct,
    create_executor_via_bot,
    login_admin,
    make_template,
    me,
)


async def _notes(cleaning_id: int, kind: str | None = None) -> list[Notification]:
    async with SessionLocal() as db:
        stmt = select(Notification).where(Notification.cleaning_id == cleaning_id).order_by(Notification.id)
        if kind:
            stmt = stmt.where(Notification.kind == kind)
        return list((await db.execute(stmt)).scalars().all())


async def test_staff_reminder_texts_recipients_and_idempotency(client):
    await login_admin(client)
    admin = await me(client)
    await connect_bot_direct(admin["id"], ADMIN_TG_ID)
    alina = await add_staff(970001, "Алина Сотрудник", bot=True)
    await add_staff(970002, "Сотрудник Без Бота", bot=False)
    await add_staff(970003, "Отключённый Сотрудник", bot=True, enabled=False)
    await make_template(client, {"Кухня": ["Протереть стол"]})

    due = local_dt_utc(future(1), 16, 0)
    r = await client.post("/api/schedule/one-off", json={"date": future(2).isoformat(), "executor_id": None})
    cleaning = r.json()
    cid = cleaning["id"]
    async with SessionLocal() as db:
        assert await send_due_staff_reminders(db, now=due - timedelta(seconds=1)) == 0
        assert await send_due_staff_reminders(db, now=due) == 1
        # Повторный запуск не дублирует
        assert await send_due_staff_reminders(db, now=due + timedelta(seconds=30)) == 0
    notes = await _notes(cid, KIND_STAFF_REMINDER)
    assert {n.user_id for n in notes} == {admin["id"], alina["id"]}
    assert len(notes) == 2
    expected = f"Завтра, {day_month(future(2))}, уборка офиса. {DEFAULT_REMINDER_TEXT}"
    assert all(n.text == expected for n in notes)
    assert all(n.status == "pending" for n in notes)

    sender = FakeSender()
    async with SessionLocal() as db:
        sent = await dispatch_pending_notifications(db, sender, now=due)
        assert sent == 2
    assert {m.chat_id for m in sender.messages} == {ADMIN_TG_ID, 970001}
    assert all(m.text == expected for m in sender.messages)
    async with SessionLocal() as db:
        after = (await db.execute(select(Notification).where(Notification.cleaning_id == cid))).scalars().all()
    assert all(n.status == "sent" and n.sent_at == due for n in after)

    # Назначили сегодняшнюю уборку позже времени напоминания → «Сегодня» и отправка сразу
    r = await client.post("/api/schedule/one-off", json={"date": today().isoformat(), "executor_id": None})
    today_cleaning = r.json()
    async with SessionLocal() as db:
        assert await send_due_staff_reminders(db, now=now_utc() + timedelta(seconds=5)) == 1
    today_notes = await _notes(today_cleaning["id"], KIND_STAFF_REMINDER)
    assert len(today_notes) == 2
    assert today_notes[0].text.startswith(f"Сегодня, {day_month(today())}, уборка офиса. ")
    assert today_notes[0].text.endswith(DEFAULT_REMINDER_TEXT)

    # Свой текст напоминания заменяет настраиваемую часть
    current = (await client.get("/api/reminder-settings")).json()
    custom = "Пожалуйста, уберите посуду и личные вещи."
    r = await client.put(
        "/api/reminder-settings",
        json={"text": custom, "time": "16:00", "version": current["version"]},
    )
    assert r.status_code == 200, r.text
    r = await client.post("/api/schedule/one-off", json={"date": future(4).isoformat(), "executor_id": None})
    custom_cleaning = r.json()
    custom_due = local_dt_utc(future(3), 16, 0)
    async with SessionLocal() as db:
        await send_due_staff_reminders(db, now=custom_due)
    custom_notes = await _notes(custom_cleaning["id"], KIND_STAFF_REMINDER)
    assert len(custom_notes) == 2
    assert all(n.text == f"Завтра, {day_month(future(4))}, уборка офиса. {custom}" for n in custom_notes)


async def test_three_attempts_retry_and_failure_labels(client):
    await login_admin(client)
    admin = await me(client)
    await connect_bot_direct(admin["id"], ADMIN_TG_ID)
    await add_staff(970011, "Второй Получатель", bot=True)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    due = local_dt_utc(future(1), 16, 0)
    r = await client.post("/api/schedule/one-off", json={"date": future(2).isoformat(), "executor_id": None})
    cleaning = r.json()
    cid = cleaning["id"]
    async with SessionLocal() as db:
        await send_due_staff_reminders(db, now=due)
    sender = FakeSender(always_fail={ADMIN_TG_ID, 970011})
    async with SessionLocal() as db:
        await dispatch_pending_notifications(db, sender, now=due)
        rows = (await db.execute(select(Notification).where(Notification.cleaning_id == cid))).scalars().all()
        assert all(n.status == "pending" and n.attempts == 1 for n in rows)
        assert all(n.next_attempt_at == due + timedelta(seconds=60) for n in rows)
        assert all(n.last_error for n in rows)
        # Раньше интервала в минуту повтор не отправляется
        await dispatch_pending_notifications(db, sender, now=due + timedelta(seconds=59))
        rows = (await db.execute(select(Notification).where(Notification.cleaning_id == cid))).scalars().all()
        assert all(n.attempts == 1 for n in rows)
        await dispatch_pending_notifications(db, sender, now=due + timedelta(seconds=60))
        rows = (await db.execute(select(Notification).where(Notification.cleaning_id == cid))).scalars().all()
        assert all(n.attempts == 2 and n.status == "pending" for n in rows)
        await dispatch_pending_notifications(db, sender, now=due + timedelta(seconds=120))
        rows = (await db.execute(select(Notification).where(Notification.cleaning_id == cid))).scalars().all()
        assert all(n.attempts == 3 and n.status == "failed" and n.failed_at is not None for n in rows)
        # После третьей неудачи попытки прекращаются
        await dispatch_pending_notifications(db, sender, now=due + timedelta(seconds=3600))
        rows = (await db.execute(select(Notification).where(Notification.cleaning_id == cid))).scalars().all()
        assert all(n.attempts == 3 for n in rows)
    assert len(sender.messages) == 0 and len(sender.calls) == 6

    # Ответственный видит рядом с уборкой, что напоминание не дошло до 2 человек
    overview = (await client.get("/api/schedule")).json()
    summary = next(c for c in overview["cleanings"] if c["id"] == cid)
    assert summary["reminder_failed_count"] == 2
    assert summary["reminder_failed_text"] == "Напоминание не дошло до 2 человек"
    detail = (await client.get(f"/api/cleanings/{cid}")).json()
    assert detail["reminder_failed_text"] == "Напоминание не дошло до 2 человек"

    # Уведомление исполнителю не дошло
    executor = await create_executor_via_bot(client, "Пётр", 970101)
    r = await client.post(
        "/api/schedule/one-off",
        json={"date": future(3).isoformat(), "executor_id": executor["id"]},
    )
    exec_cleaning = r.json()
    assert exec_cleaning["executor_notification_failed"] is False
    exec_sender = FakeSender(always_fail={970101})
    t0 = now_utc() + timedelta(seconds=5)
    async with SessionLocal() as db:
        await dispatch_pending_notifications(db, exec_sender, now=t0)
        await dispatch_pending_notifications(db, exec_sender, now=t0 + timedelta(seconds=60))
        await dispatch_pending_notifications(db, exec_sender, now=t0 + timedelta(seconds=120))
        exec_notes = (
            await db.execute(
                select(Notification).where(
                    Notification.cleaning_id == exec_cleaning["id"],
                    Notification.kind == KIND_EXECUTOR_ASSIGN_DATE,
                )
            )
        ).scalars().all()
        assert len(exec_notes) == 1 and exec_notes[0].status == "failed"
    detail = (await client.get(f"/api/cleanings/{exec_cleaning['id']}")).json()
    assert detail["executor_notification_failed"] is True
    assert detail["executor_notification_failed_text"] == "Уведомление исполнителю не дошло"
    overview = (await client.get("/api/schedule")).json()
    exec_summary = next(c for c in overview["cleanings"] if c["id"] == exec_cleaning["id"])
    assert exec_summary["executor_notification_failed"] is True


async def test_cancel_and_move_notifications_after_reminder(client):
    await login_admin(client)
    admin = await me(client)
    await connect_bot_direct(admin["id"], ADMIN_TG_ID)
    second = await add_staff(970021, "Второй Сотрудник", bot=True)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    recipients = {ADMIN_TG_ID, 970021}

    # --- Отмена после отправленного напоминания ---
    r = await client.post("/api/schedule/one-off", json={"date": future(2).isoformat(), "executor_id": None})
    c1 = r.json()
    due1 = local_dt_utc(future(1), 16, 0)
    async with SessionLocal() as db:
        await send_due_staff_reminders(db, now=due1)
        await dispatch_pending_notifications(db, FakeSender(), now=due1)
    r = await client.post(f"/api/cleanings/{c1['id']}/cancel", json={"version": c1["version"]})
    assert r.status_code == 200, r.text
    cancel_notes = await _notes(c1["id"], KIND_STAFF_CANCEL)
    assert len(cancel_notes) == 2
    assert {n.user_id for n in cancel_notes} == {admin["id"], second["id"]}
    assert all(n.text == f"Уборка {day_month(future(2))} отменена" for n in cancel_notes)
    sender = FakeSender()
    async with SessionLocal() as db:
        await dispatch_pending_notifications(db, sender, now=now_utc() + timedelta(seconds=5))
    assert {m.chat_id for m in sender.messages if m.text.startswith("Уборка ") and m.text.endswith("отменена")} == recipients
    # Второго напоминания после отмены нет
    async with SessionLocal() as db:
        assert await send_due_staff_reminders(db, now=due1 + timedelta(minutes=5)) == 0

    # --- Перенос после отправленного напоминания ---
    r = await client.post("/api/schedule/one-off", json={"date": future(3).isoformat(), "executor_id": None})
    c2 = r.json()
    due2 = local_dt_utc(future(2), 16, 0)
    async with SessionLocal() as db:
        await send_due_staff_reminders(db, now=due2)
        await dispatch_pending_notifications(db, FakeSender(), now=due2)
    r = await client.post(
        f"/api/cleanings/{c2['id']}/move", json={"date": future(5).isoformat(), "version": c2["version"]}
    )
    assert r.status_code == 200, r.text
    move_notes = await _notes(c2["id"], KIND_STAFF_MOVE)
    assert len(move_notes) == 2
    assert all(n.text == f"Уборка перенесена на {day_month(future(5))}" for n in move_notes)
    # Второго напоминания не будет: перенесённая уборка остаётся той же
    async with SessionLocal() as db:
        assert await send_due_staff_reminders(db, now=local_dt_utc(future(4), 16, 0)) == 0
    assert len(await _notes(c2["id"], KIND_STAFF_REMINDER)) == 2
    # После переноса напоминание по новой дате тоже не отправляется
    async with SessionLocal() as db:
        assert await send_due_staff_reminders(db, now=local_dt_utc(future(4), 16, 0) + timedelta(hours=1)) == 0

    # --- Перенос до напоминания: сообщения о переносе нет, срок пересчитан ---
    r = await client.post("/api/schedule/one-off", json={"date": future(4).isoformat(), "executor_id": None})
    c3 = r.json()
    r = await client.post(
        f"/api/cleanings/{c3['id']}/move", json={"date": future(6).isoformat(), "version": c3["version"]}
    )
    assert r.status_code == 200, r.text
    c3 = r.json()
    assert await _notes(c3["id"], KIND_STAFF_MOVE) == []
    async with SessionLocal() as db:
        row = await db.get(Cleaning, c3["id"])
        assert row.reminder_due_at == local_dt_utc(future(5), 16, 0)
        assert row.reminder_sent_at is None
        # Не отправлять по старой дате
        assert await send_due_staff_reminders(db, now=local_dt_utc(future(3), 16, 0)) == 0
        # Отправляется по новой дате; текст «Завтра»
        assert await send_due_staff_reminders(db, now=local_dt_utc(future(5), 16, 0)) == 1
    notes3 = await _notes(c3["id"], KIND_STAFF_REMINDER)
    assert len(notes3) == 2
    assert notes3[0].text == f"Завтра, {day_month(future(6))}, уборка офиса. {DEFAULT_REMINDER_TEXT}"

    # --- Отмена до напоминания: сообщений нет ---
    r = await client.post("/api/schedule/one-off", json={"date": future(7).isoformat(), "executor_id": None})
    c4 = r.json()
    r = await client.post(f"/api/cleanings/{c4['id']}/cancel", json={"version": c4["version"]})
    assert r.status_code == 200
    assert await _notes(c4["id"]) == []
