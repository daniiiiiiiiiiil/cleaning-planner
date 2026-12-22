"""Сетевые настройки Telegram: прокси, aiogram-сессия и диагностика доступности.

Единый источник для бота, планировщика и healthcheck-эндпоинта API.
Токен бота и пароль прокси никогда не попадают в логи и в ответ диагностики.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.config import settings
from app.core.logging import mask_tokens

TELEGRAM_API_ORIGIN = "https://api.telegram.org"


def resolve_telegram_proxy() -> str | None:
    """Приоритет: TELEGRAM_PROXY → HTTPS_PROXY → HTTP_PROXY → ALL_PROXY."""
    for value in (
        settings.telegram_proxy,
        settings.https_proxy,
        settings.http_proxy,
        settings.all_proxy,
    ):
        candidate = (value or "").strip()
        if candidate:
            return candidate
    return None


def mask_proxy_url(proxy_url: str | None) -> str | None:
    """Скрывает логин/пароль прокси в строке для логов и диагностики."""
    if not proxy_url:
        return None
    try:
        parts = urlsplit(proxy_url)
        if not parts.scheme or not parts.hostname:
            return "***"
        host = parts.hostname
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urlunsplit((parts.scheme, netloc, "", "", ""))
    except ValueError:
        return "***"


def create_aiogram_session(proxy_url: str | None = None):
    """AiohttpSession с явным прокси для aiogram 3.x."""
    from aiogram.client.session.aiohttp import AiohttpSession

    return AiohttpSession(proxy=(proxy_url or "").strip() or None)


def create_telegram_bot(token: str, proxy_url: str | None = None):
    """Bot для polling/отправки: всегда через ту же прокси-фабрику."""
    from aiogram import Bot

    return Bot(token=token, session=create_aiogram_session(proxy_url))


def create_telegram_http_client(
    proxy_url: str | None = None,
    *,
    timeout: float | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """httpx-клиент для проверки доступности без наследования чужих env-прокси."""
    return httpx.AsyncClient(
        proxy=(proxy_url or "").strip() or None,
        timeout=httpx.Timeout(timeout or settings.telegram_health_timeout_seconds),
        transport=transport,
        trust_env=False,
    )


@dataclass(slots=True)
class TelegramConnectivity:
    ok: bool
    status: str  # ok | not_configured | unauthorized | http_error | timeout | network_error
    detail: str
    proxy: str | None = None
    bot_username: str | None = None
    latency_ms: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sanitize_error(exc: Exception, token: str) -> str:
    text = str(exc) or exc.__class__.__name__
    if token:
        text = text.replace(token, "***")
    text = mask_tokens(text)
    return text[:500]


async def check_telegram_connectivity(
    *,
    token: str | None = None,
    proxy_url: str | None = None,
    timeout: float | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> TelegramConnectivity:
    """Проверить api.telegram.org через тот же прокси, что используют бот и scheduler.

    Для проверки используется getMe; при отсутствии токена — только корень API.
    Возвращает безопасный результат: без токена и без пароля прокси.
    """
    bot_token = settings.telegram_bot_token.strip() if token is None else token.strip()
    masked_proxy = mask_proxy_url(proxy_url)
    if bot_token:
        url = f"{TELEGRAM_API_ORIGIN}/bot{bot_token}/getMe"
    else:
        url = f"{TELEGRAM_API_ORIGIN}/"
    started = time.perf_counter()
    try:
        async with create_telegram_http_client(
            proxy_url, timeout=timeout, transport=transport
        ) as client:
            response = await client.get(url)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if not bot_token:
            return TelegramConnectivity(
                ok=True,
                status="not_configured",
                detail="api.telegram.org доступен, но TELEGRAM_BOT_TOKEN не задан",
                proxy=masked_proxy,
                latency_ms=latency_ms,
            )
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code == 200 and payload.get("ok") is True:
            result = payload.get("result") or {}
            return TelegramConnectivity(
                ok=True,
                status="ok",
                detail="Telegram API доступен",
                proxy=masked_proxy,
                bot_username=result.get("username"),
                latency_ms=latency_ms,
            )
        if response.status_code in (401, 403, 404):
            return TelegramConnectivity(
                ok=False,
                status="unauthorized",
                detail="Telegram отклонил токен бота — проверьте TELEGRAM_BOT_TOKEN",
                proxy=masked_proxy,
                latency_ms=latency_ms,
            )
        return TelegramConnectivity(
            ok=False,
            status="http_error",
            detail=f"Telegram API ответил HTTP {response.status_code}",
            proxy=masked_proxy,
            latency_ms=latency_ms,
        )
    except httpx.TimeoutException as exc:
        return TelegramConnectivity(
            ok=False,
            status="timeout",
            detail=(
                "Таймаут соединения с api.telegram.org"
                + (f" через прокси {masked_proxy}" if masked_proxy else "")
                + f": {_sanitize_error(exc, bot_token)}"
            ),
            proxy=masked_proxy,
        )
    except httpx.HTTPError as exc:
        return TelegramConnectivity(
            ok=False,
            status="network_error",
            detail=(
                "Нет соединения с api.telegram.org"
                + (f" через прокси {masked_proxy}" if masked_proxy else " (прокси не задан)")
                + f": {_sanitize_error(exc, bot_token)}"
            ),
            proxy=masked_proxy,
        )
    except Exception as exc:  # noqa: BLE001 - диагностика не должна ронять приложение
        return TelegramConnectivity(
            ok=False,
            status="network_error",
            detail=f"Ошибка проверки Telegram API: {_sanitize_error(exc, bot_token)}",
            proxy=masked_proxy,
        )
