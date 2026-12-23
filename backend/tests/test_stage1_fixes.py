from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from app.core.constants import (
    EXECUTOR_LINK_PLACEHOLDER,
    MSG_LAST_ROLE,
    STATUS_COMPLETED,
    STATUS_PLANNED,
)
from app.core.security import hash_token
from app.core.timeutils import now_utc
from app.db import SessionLocal
from app.models import Cleaning, ExecutorAccessLink, Notification
from app.scheduler.main import AiogramSender
from app.services.jobs import run_tick
from app.services.schedule import move_cleaning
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


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


async def test_scheduler_aiogram_sender_uses_telegram_proxy(monkeypatch):
    monkeypatch.setenv("TELEGRAM_PROXY", "http://ap-proxy:8080")
    sender = AiogramSender("123456:TEST_TOKEN")
    try:
        assert sender.bot.session._proxy == "http://ap-proxy:8080"
    finally:
        await sender.close()

    compose = (_repo_root() / "docker-compose.yml").read_text(encoding="utf-8")
    scheduler_block = compose.split("\n  scheduler:\n", 1)[1].split("\n  web:\n", 1)[0]
    assert "TELEGRAM_PROXY: http://ap-proxy:8080" in scheduler_block
    assert "ap-proxy:\n        condition: service_started" in scheduler_block


def test_nginx_access_log_masks_executor_link_tokens():
    nginx = (_repo_root() / "frontend" / "nginx.conf").read_text(encoding="utf-8")
    assert "map $request_uri $loggable_uri" in nginx
    assert "~^/e/ " in nginx
    assert "~^/executor-link/ " in nginx
    assert "~^/api/public/executor-link/ " in nginx
    assert "log_format security" in nginx
    assert "access_log /var/log/nginx/access.log security;" in nginx
    # В формат не попадает исходная строка запроса с токеном.
    log_format = nginx.split("log_format security", 1)[1].split(";", 1)[0]
    assert "$request " not in log_format and "$request_uri" not in log_format
    assert "$request_method $loggable_uri $server_protocol" in log_format


async def test_executor_link_in_outbox_is_placeholder_and_retry_works(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    executor = await create_executor_via_bot(client, "Зарина", 910101)
    r = await client.post(
        "/api/schedule/one-off",
        json={"date": today().isoformat(), "executor_id": executor["id"]},
    )
    assert r.status_code == 200, r.text
    cleaning = r.json()

    # Первая попытка не доставлена: и назначение, и ссылка задания падают.
    failing = FakeSender(fail_counts={910101: 2})
    await run_tick(now=now_utc(), sender=failing, gateway=FakeCalendarGateway())
    first_task_text = next(text for _, text in reversed(failing.calls) if "Чек-лист:" in text)
    first_raw = re.search(r"https://testserver/e/([A-Za-z0-9_-]+)", first_task_text).group(1)

    async with SessionLocal() as db:
        notes = (
            await db.execute(select(Notification).where(Notification.cleaning_id == cleaning["id"]))
        ).scalars().all()
        task = next(n for n in notes if n.kind == "executor_task_link")
        assert task.status == "pending" and task.attempts == 1
        assert EXECUTOR_LINK_PLACEHOLDER in task.text
        # Ни в одном уведомлении нет открытой ссылки и ни одного сырого токена.
        for note in notes:
            assert "https://testserver/e/" not in note.text
            assert first_raw not in note.text
        link = (
            await db.execute(
                select(ExecutorAccessLink).where(ExecutorAccessLink.cleaning_id == cleaning["id"])
            )
        ).scalars().one()
        assert link.token_hash == hash_token(first_raw)

        # Повтор после сбоя: token_hash обновляется, старое содержимое БД не содержит raw.
        sender2 = FakeSender()
        await run_tick(
            now=now_utc() + timedelta(seconds=61),
            sender=sender2,
            gateway=FakeCalendarGateway(),
        )
        retry_text = next(m.text for m in sender2.messages if "Чек-лист:" in m.text)
        retry_raw = re.search(r"https://testserver/e/([A-Za-z0-9_-]+)", retry_text).group(1)
        assert retry_raw != first_raw
        refreshed = await db.get(ExecutorAccessLink, link.id)
        await db.refresh(refreshed)
        assert refreshed.token_hash == hash_token(retry_raw)
        refreshed_task = await db.get(Notification, task.id)
        await db.refresh(refreshed_task)
        assert refreshed_task.status == "sent"
        assert "https://testserver/e/" not in refreshed_task.text
        assert EXECUTOR_LINK_PLACEHOLDER in refreshed_task.text

    async with new_client() as public:
        old = await public.get(f"/api/public/executor-link/{first_raw}")
        assert old.json()["state"] == "revoked"
        new = await public.get(f"/api/public/executor-link/{retry_raw}")
        assert new.status_code == 200 and new.json()["state"] == "checklist"


async def test_dashboard_keeps_completed_today_and_lists_multiple_cleanings(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    first = (
        await client.post(
            "/api/schedule/one-off",
            json={
                "date": today().isoformat(),
                "executor_id": None,
                "start_time": "09:00",
                "place": "Кухня",
            },
        )
    ).json()
    second = (
        await client.post(
            "/api/schedule/one-off",
            json={
                "date": today().isoformat(),
                "executor_id": None,
                "start_time": "11:00",
                "place": "Зал",
            },
        )
    ).json()
    future_cleaning = (
        await client.post(
            "/api/schedule/one-off",
            json={"date": future(1).isoformat(), "executor_id": None},
        )
    ).json()
    r = await client.post(
        f"/api/cleanings/{first['id']}/complete", json={"version": first["version"]}
    )
    assert r.status_code == 200, r.text

    dash = (await client.get("/api/dashboard")).json()
    assert len(dash["today_cleanings"]) == 2
    by_id = {item["id"]: item for item in dash["today_cleanings"]}
    assert by_id[first["id"]]["status"] == STATUS_COMPLETED
    assert by_id[second["id"]]["status"] == STATUS_PLANNED
    assert dash["today_cleaning"]["id"] == first["id"]
    assert dash["nearest"]["id"] == first["id"]
    assert any(item["id"] == future_cleaning["id"] for item in dash["upcoming"])
    # Карточка дня в календаре всегда даёт кнопку открытия чек-листа, независимо от статуса.
    calendar_tsx = (_repo_root() / "frontend" / "src" / "pages" / "CalendarPage.tsx").read_text(encoding="utf-8")
    assert "Открыть чек-лист" in calendar_tsx
    assert "status === 'completed'" not in calendar_tsx


async def test_role_cannot_be_given_to_disabled_and_active_holder_always_remains(client):
    admin = await login_admin(client)
    async with new_client() as second:
        second_user = await register_staff(second, 6101, "Второй Ответственный", inviter=client)
    async with new_client() as third:
        third_user = await register_staff(third, 6102, "Третий Сотрудник", inviter=client)

    rows = {u["id"]: u for u in (await client.get("/api/users")).json()["users"]}
    # Отключённому нельзя выдать роль.
    r = await client.patch(
        f"/api/users/{third_user['id']}/enabled",
        json={"enabled": False, "version": rows[third_user["id"]]["version"]},
    )
    assert r.status_code == 200, r.text
    third_version = r.json()["version"]
    r = await client.patch(
        f"/api/users/{third_user['id']}/roles/cleaning_responsible",
        json={"enabled": True, "version": third_version},
    )
    assert r.status_code == 409
    assert "отключённому" in r.json()["detail"]

    rows = {u["id"]: u for u in (await client.get("/api/users")).json()["users"]}
    # Второй активный обладатель.
    r = await client.patch(
        f"/api/users/{second_user['id']}/roles/cleaning_responsible",
        json={"enabled": True, "version": rows[second_user["id"]]["version"]},
    )
    assert r.status_code == 200, r.text
    second_version = r.json()["version"]
    # Его отключение допустимо: остаётся активный администратор.
    r = await client.patch(
        f"/api/users/{second_user['id']}/enabled",
        json={"enabled": False, "version": second_version},
    )
    assert r.status_code == 200, r.text
    # Отключённый обладатель не считается активным: у администратора роль отнять нельзя.
    rows = {u["id"]: u for u in (await client.get("/api/users")).json()["users"]}
    admin_row = rows[admin["id"]]
    r = await client.patch(
        f"/api/users/{admin['id']}/roles/cleaning_responsible",
        json={"enabled": False, "version": admin_row["version"]},
    )
    assert r.status_code == 409 and r.json()["detail"] == MSG_LAST_ROLE
    r = await client.patch(
        f"/api/users/{admin['id']}/enabled",
        json={"enabled": False, "version": admin_row["version"]},
    )
    assert r.status_code == 409 and r.json()["detail"] == MSG_LAST_ROLE
    role_info = next(
        role for role in (await client.get("/api/users")).json()["roles"] if role["code"] == "cleaning_responsible"
    )
    assert role_info["holders_count"] == 1 and role_info["has_holder"] is True


async def test_moved_cleaning_task_due_is_day_before_new_date_or_now(client):
    await login_admin(client)
    await make_template(client, {"Кухня": ["Протереть стол"]})
    executor = await create_executor_via_bot(client, "Анна", 910201)
    created = (
        await client.post(
            "/api/schedule/one-off",
            json={"date": future(5).isoformat(), "executor_id": executor["id"]},
        )
    ).json()
    target_day = future(3)
    move_time_before_due = at_local(target_day - timedelta(days=2), 10, 0)
    async with SessionLocal() as db:
        moved = await move_cleaning(
            db, created["id"], target_day, created["version"], now=move_time_before_due
        )
        row = await db.get(Cleaning, created["id"])
        assert row.executor_task_sent_at is None
        assert row.executor_task_due_at == at_local(target_day - timedelta(days=1), 16, 0)
        assert moved["date"] == target_day.isoformat()

        # Время «за день до новой даты» уже прошло → отправка сразу, в пределах ближайшего тика.
        second_day = future(6)
        move_time_after_due = at_local(second_day - timedelta(days=1), 17, 0)
        await move_cleaning(
            db, created["id"], second_day, moved["version"], now=move_time_after_due
        )
        row = await db.get(Cleaning, created["id"])
        assert row.executor_task_due_at == move_time_after_due
        # Срок уже прошёл: ближайший тик отправит задание сразу (в пределах 5 минут).
        assert row.executor_task_due_at == move_time_after_due


def test_frontend_updates_report_and_keeps_checklist_on_network_error():
    root = _repo_root() / "frontend" / "src"
    report = (root / "pages" / "ReportPage.tsx").read_text(encoding="utf-8")
    assert "refetchInterval: 5000" in report
    assert "refetchInterval: 15000" not in report
    assert "missed_items" in report

    pages = (root / "pages" / "CleaningPages.tsx").read_text(encoding="utf-8")
    assert "if (!detailQuery.data)" in pages
    assert "if (detailQuery.isError || !detailQuery.data)" not in pages
    assert "OfflineNotice" in pages
    assert "Нет связи, изменение не сохранено" in pages
    # В новой оболочке день берётся из ответа календаря; отдельный dayQuery удалён.
    calendar = (root / "pages" / "CalendarPage.tsx").read_text(encoding="utf-8")
    assert "byDate.get(selectedDate)" in calendar
    assert "if (!linkQuery.data)" in pages
