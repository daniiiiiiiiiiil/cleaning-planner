from __future__ import annotations

from tests.helpers import login_admin, me, make_template, login_existing
from tests.conftest import today, future


async def test_health_and_initial_admin_login(client):
    r = await client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    r = await client.get("/api/auth/me")
    assert r.status_code == 401

    user = await login_admin(client)
    assert user["full_name"] == "Администратор Офиса"
    assert user["is_system_admin"] is True
    assert "cleaning_responsible" in user["roles"]

    info = await me(client)
    assert info["is_cleaning_responsible"] is True


async def test_template_and_one_off_smoke(client):
    await login_admin(client)
    r = await client.get("/api/template")
    assert r.status_code == 200, r.text
    assert r.json()["is_empty"] is True
    tmpl = await make_template(client, {"Кухня": ["Протереть столешницу", "Вымыть холодильник"]})
    assert tmpl["total_items"] == 2

    r = await client.post("/api/schedule/one-off", json={"date": future(1).isoformat(), "executor_id": None})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "planned"
    assert data["executor_unassigned"] is True
    assert data["date"] == future(1).isoformat()

    r = await client.get("/api/schedule")
    assert r.status_code == 200, r.text
    assert len(r.json()["cleanings"]) == 1
