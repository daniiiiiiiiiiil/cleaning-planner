from app.db import SessionLocal
from app.services import bot_login
from tests.conftest import ADMIN_TG_ID


async def _start(client):
    data = (await client.post("/api/auth/bot-login/start")).json()
    return data["secret"], data["url"].split("start=login_")[1]


async def _confirm(code, telegram_id):
    async with SessionLocal() as db:
        return await bot_login.confirm(db, code, telegram_id, "someone")


async def test_bot_login(client):
    secret, code = await _start(client)
    body = {"bot_secret": secret}
    assert (await client.post("/api/auth/telegram", json=body)).status_code == 401
    assert await _confirm(code, ADMIN_TG_ID)
    assert not await _confirm(code, 42)
    assert (await client.post("/api/auth/bot-login/status", json={"secret": secret})).json() == {"confirmed": True}
    assert (await client.post("/api/auth/telegram", json=body)).json()["status"] == "authenticated"
    assert (await client.get("/api/auth/me")).status_code == 200
    assert (await client.post("/api/auth/telegram", json=body)).status_code == 401


async def test_stranger_is_rejected(client):
    secret, code = await _start(client)
    assert await _confirm(code, 42)
    assert (await client.post("/api/auth/telegram", json={"bot_secret": secret})).status_code == 403
