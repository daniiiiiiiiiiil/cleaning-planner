from __future__ import annotations

import asyncio
import json
import shutil
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from app.config import settings
from app.core import telegram_network as telegram_network
from app.core.security import invite_link, public_url, telegram_bot_link
from app.core.timeutils import now_utc
from app.db import SessionLocal
from app.models import Notification
from app.services import diagnostics


def test_mask_tokens_covers_bot_api_url_and_proxy_credentials():
    from app.core.logging import mask_tokens

    text = (
        'HTTP Request: GET "https://api.telegram.org/bot123456:FAKE_SECRET_TOKEN/getMe" '
        "via http://proxyuser:proxy-pass@ap-proxy:8080 "
        "poll /api/auth/login-link/AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    )
    masked = mask_tokens(text)
    assert "FAKE_SECRET_TOKEN" not in masked
    assert "proxy-pass" not in masked
    assert "AbCdEfGhIjKlMnOpQrStUvWxYz012345" not in masked
    assert "/bot123456:***/getMe" in masked
    assert "http://proxyuser:***@ap-proxy:8080" in masked
    assert "/api/auth/login-link/***" in masked


# ---------------------------------------------------------------------------
# Прокси для Telegram: конфиг бота/scheduler, маскирование, проверка API
# ---------------------------------------------------------------------------


def test_telegram_proxy_precedence_and_masking(monkeypatch):
    monkeypatch.setattr(settings, "telegram_proxy", "http://ap-proxy:8080")
    monkeypatch.setattr(settings, "https_proxy", "http://https-proxy:3128")
    monkeypatch.setattr(settings, "http_proxy", "http://http-proxy:3128")
    monkeypatch.setattr(settings, "all_proxy", "socks5://all-proxy:1080")
    assert telegram_network.resolve_telegram_proxy() == "http://ap-proxy:8080"

    monkeypatch.setattr(settings, "telegram_proxy", "")
    assert telegram_network.resolve_telegram_proxy() == "http://https-proxy:3128"

    monkeypatch.setattr(settings, "https_proxy", "")
    assert telegram_network.resolve_telegram_proxy() == "http://http-proxy:3128"

    monkeypatch.setattr(settings, "http_proxy", "")
    assert telegram_network.resolve_telegram_proxy() == "socks5://all-proxy:1080"

    monkeypatch.setattr(settings, "all_proxy", "")
    assert telegram_network.resolve_telegram_proxy() is None

    masked = telegram_network.mask_proxy_url("http://user:super-secret@ap-proxy:8080/path")
    assert masked == "http://ap-proxy:8080"
    assert "super-secret" not in masked and "user" not in masked


async def test_aiogram_session_and_bot_use_proxy():
    session = telegram_network.create_aiogram_session("http://ap-proxy:8080")
    try:
        assert session._proxy == "http://ap-proxy:8080"
    finally:
        await session.close()

    bot = telegram_network.create_telegram_bot("123456:TEST_TOKEN", "http://ap-proxy:8080")
    try:
        assert bot.session._proxy == "http://ap-proxy:8080"
    finally:
        await bot.session.close()

    session_no_proxy = telegram_network.create_aiogram_session(None)
    try:
        assert session_no_proxy._proxy is None
    finally:
        await session_no_proxy.close()


async def test_telegram_connectivity_uses_explicit_proxy_and_trust_env_false(monkeypatch):
    captured: dict = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"ok": True, "result": {"id": 1, "is_bot": True, "username": "office_test_bot"}}

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            captured["url"] = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            captured["url"] = url
            return FakeResponse()

    monkeypatch.setattr(telegram_network.httpx, "AsyncClient", FakeAsyncClient)
    result = await telegram_network.check_telegram_connectivity(
        token="123456:SECRET_TOKEN", proxy_url="http://ap-proxy:8080", timeout=2
    )
    assert captured["proxy"] == "http://ap-proxy:8080"
    assert captured["trust_env"] is False
    assert captured["url"].startswith("https://api.telegram.org/bot123456:SECRET_TOKEN/getMe")
    assert result.ok is True and result.status == "ok"
    assert result.bot_username == "office_test_bot"
    assert result.proxy == "http://ap-proxy:8080"
    assert "SECRET_TOKEN" not in json.dumps(result.as_dict(), ensure_ascii=False)


async def test_telegram_connectivity_network_error_is_sanitized(monkeypatch):
    class FailingClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            raise httpx.ConnectError(f"cannot connect to {url} via proxy")

    monkeypatch.setattr(telegram_network.httpx, "AsyncClient", FailingClient)
    result = await telegram_network.check_telegram_connectivity(
        token="123456:SUPER_SECRET_TOKEN",
        proxy_url="http://partner:proxy-password@ap-proxy:8080",
        timeout=2,
    )
    assert result.ok is False
    assert result.status == "network_error"
    text = json.dumps(result.as_dict(), ensure_ascii=False)
    assert "SUPER_SECRET_TOKEN" not in text
    assert "proxy-password" not in text
    assert "Нет соединения с api.telegram.org" in result.detail
    assert result.proxy == "http://ap-proxy:8080"


async def test_telegram_connectivity_unauthorized_and_not_configured(monkeypatch):
    class UnauthorizedClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            return httpx.Response(401, json={"ok": False})

    monkeypatch.setattr(telegram_network.httpx, "AsyncClient", UnauthorizedClient)
    result = await telegram_network.check_telegram_connectivity(token="123456:bad", proxy_url=None)
    assert result.ok is False and result.status == "unauthorized"

    class ReachableClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            assert url == "https://api.telegram.org/"
            return httpx.Response(404, text="not found")

    monkeypatch.setattr(telegram_network.httpx, "AsyncClient", ReachableClient)
    no_token = await telegram_network.check_telegram_connectivity(token="", proxy_url=None)
    assert no_token.ok is True and no_token.status == "not_configured"


async def test_official_http_client_accepts_proxy_without_real_network():
    async with telegram_network.create_telegram_http_client(
        "http://ap-proxy:8080", timeout=1
    ) as client:
        assert client is not None


# ---------------------------------------------------------------------------
# Nginx: статическая проверка resolver + переменной upstream
# ---------------------------------------------------------------------------


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("config_name", ["nginx.conf", "nginx.http.conf"])
def test_nginx_resolves_api_dynamically(config_name: str):
    text = (_repo_root() / "frontend" / config_name).read_text(encoding="utf-8")
    compact = " ".join(text.split())
    assert "resolver 127.0.0.11 valid=10s ipv6=off;" in compact
    assert "set $api_upstream http://api:8000;" in compact
    assert "proxy_pass $api_upstream;" in compact
    assert "proxy_pass http://api:8000" not in compact
    assert "resolver_timeout 5s;" in compact


def test_nginx_entrypoint_supports_http_only_mode_and_both_configs():
    root = _repo_root()
    entrypoint = (root / "frontend" / "docker-entrypoint.sh").read_text(encoding="utf-8")
    dockerfile = (root / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert "HTTP_ONLY" in entrypoint
    assert "office-http.conf" in entrypoint and "office-https.conf" in entrypoint
    assert "office-https.conf" in dockerfile and "office-http.conf" in dockerfile
    assert (root / "frontend" / "nginx.http.conf").is_file()


# ---------------------------------------------------------------------------
# Конфигурация PUBLIC_BASE_URL (с портом и без), CORS, локальный HTTP
# ---------------------------------------------------------------------------


def test_public_base_url_with_and_without_port(monkeypatch):
    monkeypatch.setattr(settings, "public_base_url", "https://office.example.ru")
    assert public_url("invite/abc") == "https://office.example.ru/invite/abc"
    assert invite_link("tok") == "https://office.example.ru/invite/tok"
    assert telegram_bot_link("login_x") == "https://t.me/office_test_bot?start=login_x"

    monkeypatch.setattr(settings, "public_base_url", "https://office.example.ru:8443/")
    assert public_url("/e/token") == "https://office.example.ru:8443/e/token"
    assert invite_link("tok") == "https://office.example.ru:8443/invite/tok"

    monkeypatch.setattr(settings, "public_base_url", "http://localhost:8080")
    assert invite_link("tok") == "http://localhost:8080/invite/tok"


def test_cors_origins_normalized_and_include_public_base_url(monkeypatch):
    monkeypatch.setattr(settings, "public_base_url", "https://office.example.ru:8443/some/path")
    monkeypatch.setattr(settings, "cors_origins", "https://office.example.ru:8443/, http://localhost:8080/")
    assert settings.cors_origin_list == [
        "https://office.example.ru:8443",
        "http://localhost:8080",
    ]

    monkeypatch.setattr(settings, "public_base_url", "http://localhost:8080")
    monkeypatch.setattr(settings, "cors_origins", "https://other.example")
    assert settings.cors_origin_list == ["https://other.example", "http://localhost:8080"]


# ---------------------------------------------------------------------------
# Диагностика: health/full
# ---------------------------------------------------------------------------


def test_service_account_json_presence_and_validation(monkeypatch):
    tmp_path = Path(__file__).resolve().parent / ".tmp_sa_test"
    shutil.rmtree(tmp_path, ignore_errors=True)
    tmp_path.mkdir(parents=True, exist_ok=True)
    try:
        _check_service_account_json_files(tmp_path, monkeypatch)
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def _check_service_account_json_files(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "google_calendar_id", "calendar@example.com")
    missing = tmp_path / "missing.json"
    monkeypatch.setattr(settings, "google_service_account_file", str(missing))
    info = diagnostics.inspect_google_service_account()
    assert info["ok"] is False and info["status"] == "file_missing"

    invalid = tmp_path / "invalid.json"
    invalid.write_text("not a json", encoding="utf-8")
    monkeypatch.setattr(settings, "google_service_account_file", str(invalid))
    info = diagnostics.inspect_google_service_account()
    assert info["ok"] is False and info["status"] == "invalid_json"

    not_sa = tmp_path / "not-sa.json"
    not_sa.write_text(json.dumps({"type": "authorized_user"}), encoding="utf-8")
    monkeypatch.setattr(settings, "google_service_account_file", str(not_sa))
    info = diagnostics.inspect_google_service_account()
    assert info["ok"] is False and info["status"] == "not_service_account"

    valid = tmp_path / "sa.json"
    valid.write_text(
        json.dumps(
            {
                "type": "service_account",
                "client_email": "robot@project.iam.gserviceaccount.com",
                "private_key": "-----BEGIN PRIVATE KEY-----\nDEMO\n-----END PRIVATE KEY-----\n",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "google_service_account_file", str(valid))
    info = diagnostics.inspect_google_service_account()
    assert info["ok"] is True and info["status"] == "ok"
    assert info["file_exists"] is True and info["json_valid"] is True
    assert info["client_email_masked"] == "r***@project.iam.gserviceaccount.com"
    assert "private_key" not in info and "PRIVATE KEY" not in json.dumps(info)


async def test_google_calendar_not_configured_and_probe_error_are_reported(monkeypatch):
    monkeypatch.setattr(settings, "google_calendar_id", "")
    monkeypatch.setattr(settings, "google_service_account_file", "")
    not_configured = await diagnostics.check_google_calendar_access()
    assert not_configured["status"] == "not_configured" and not_configured["ok"] is False

    monkeypatch.setattr(settings, "google_calendar_id", "calendar@example.com")
    monkeypatch.setattr(settings, "google_service_account_file", "/tmp/whatever.json")

    def raising_probe():
        raise RuntimeError("network unreachable")

    monkeypatch.setattr(diagnostics, "_probe_calendar_sync", raising_probe)
    failed = await diagnostics.check_google_calendar_access(
        {"ok": True, "status": "ok"}, timeout=1
    )
    assert failed["ok"] is False and failed["status"] == "network_error"
    assert "события не читаются" in failed["read_mode"]


async def test_health_full_reports_telegram_google_and_outbox(client, monkeypatch):
    monkeypatch.setattr(settings, "google_calendar_id", "calendar@example.com")
    monkeypatch.setattr(settings, "google_service_account_file", "/tmp/demo-sa.json")

    async def fake_telegram_check(**kwargs):
        assert kwargs["proxy_url"] is None
        return telegram_network.TelegramConnectivity(
            ok=True,
            status="ok",
            detail="Telegram API доступен",
            proxy=None,
            bot_username="office_test_bot",
            latency_ms=12,
        )

    async def fake_calendar_check(account, **kwargs):
        return {
            "ok": True,
            "status": "ok",
            "detail": "Календарь доступен сервисному аккаунту (метаданные получены)",
            "read_mode": "calendars.get (метаданные; события не читаются)",
        }

    monkeypatch.setattr(diagnostics, "check_telegram_connectivity", fake_telegram_check)
    monkeypatch.setattr(
        diagnostics,
        "inspect_google_service_account",
        lambda: {
            "ok": True,
            "status": "ok",
            "detail": "JSON сервисного аккаунта найден и корректен",
            "calendar_configured": True,
            "file_exists": True,
            "json_valid": True,
        },
    )
    monkeypatch.setattr(diagnostics, "check_google_calendar_access", fake_calendar_check)

    # Очередь outbox: pending с наступившим сроком и failed
    async with SessionLocal() as db:
        db.add(
            Notification(
                recipient_type="user",
                chat_id=1,
                kind="test",
                text="pending",
                status="pending",
                attempts=0,
                max_attempts=3,
                next_attempt_at=now_utc() - timedelta(seconds=10),
            )
        )
        db.add(
            Notification(
                recipient_type="user",
                chat_id=1,
                kind="test",
                text="failed",
                status="failed",
                attempts=3,
                max_attempts=3,
                next_attempt_at=now_utc(),
                failed_at=now_utc(),
            )
        )
        await db.commit()

    response = await client.get("/api/health/full")
    assert response.status_code == 200, response.text
    data = response.json()
    assert response.headers.get("cache-control") == "no-store"
    assert data["database"]["ok"] is True
    assert data["telegram_api"]["status"] == "ok"
    assert data["telegram_api"]["bot_username"] == "office_test_bot"
    assert data["google_service_account"]["ok"] is True
    assert data["google_calendar"]["ok"] is True
    assert data["google_calendar"]["read_mode"].startswith("calendars.get")
    assert data["outbox"]["status_counts"]["pending"] == 1
    assert data["outbox"]["status_counts"]["failed"] == 1
    assert data["outbox"]["pending_due_now"] == 1
    assert data["outbox"]["oldest_pending_at"] is not None
    # failed в outbox → общий статус degraded, но эндпоинт отвечает 200 и подробностями
    assert data["status"] == "degraded"


async def test_health_full_degrades_when_telegram_unavailable(client, monkeypatch):
    async def failed_telegram_check(**kwargs):
        return telegram_network.TelegramConnectivity(
            ok=False,
            status="network_error",
            detail="Нет соединения с api.telegram.org через прокси http://ap-proxy:8080",
            proxy="http://ap-proxy:8080",
        )

    monkeypatch.setattr(diagnostics, "check_telegram_connectivity", failed_telegram_check)
    monkeypatch.setattr(settings, "google_calendar_id", "")
    response = await client.get("/api/health/full")
    data = response.json()
    assert response.status_code == 200
    assert data["status"] == "degraded"
    assert data["telegram_api"]["status"] == "network_error"
    assert data["google_calendar"]["status"] == "not_configured"
    # Обычный liveness healthcheck остаётся быстрым и 200 для Docker
    live = await client.get("/api/health")
    assert live.status_code == 200 and live.json()["status"] == "ok"


async def test_health_full_requires_no_auth_and_does_not_return_secrets(client, monkeypatch):
    async def fake_telegram(**kwargs):
        return telegram_network.TelegramConnectivity(
            ok=False,
            status="unauthorized",
            detail="Telegram отклонил токен бота — проверьте TELEGRAM_BOT_TOKEN",
            proxy=None,
        )

    monkeypatch.setattr(diagnostics, "check_telegram_connectivity", fake_telegram)
    response = await client.get("/api/health/full")
    text = response.text
    assert response.status_code == 200
    assert "TEST_TOKEN" not in text
    assert "123456:" not in text
    assert "PRIVATE KEY" not in text
