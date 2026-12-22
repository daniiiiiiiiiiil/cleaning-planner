from __future__ import annotations

import asyncio
import logging

from aiogram import Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from app.config import settings
from app.core.logging import configure_logging
from app.core.telegram_network import (
    check_telegram_connectivity,
    create_telegram_bot,
    mask_proxy_url,
    resolve_telegram_proxy,
)
from app.db import SessionLocal
from app.services.bot_actions import handle_bot_start, handle_bot_text
from app.services.jobs import touch_heartbeat

logger = logging.getLogger("app.bot")
router = Router()


@router.message(CommandStart())
async def on_start(message: Message, command: CommandObject) -> None:
    if message.from_user is None:
        return

    async with SessionLocal() as db:
        reply = await handle_bot_start(
            db,
            command.args or "",
            message.from_user.id,
            message.chat.id,
            telegram_username=message.from_user.username,
        )

    await message.answer(reply)


@router.message(Command("help"))
async def on_help(message: Message) -> None:
    from app.services.bot_actions import BOT_HELP_TEXT

    await message.answer(BOT_HELP_TEXT)


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message) -> None:
    if message.from_user is None or not message.text:
        return

    async with SessionLocal() as db:
        reply = await handle_bot_text(
            db,
            message.from_user.id,
            message.text,
        )

    if reply:
        await message.answer(reply)


async def heartbeat_loop(extra_details: dict | None = None) -> None:
    while True:
        try:
            async with SessionLocal() as db:
                await touch_heartbeat(
                    db,
                    "bot",
                    details={
                        "username": settings.telegram_bot_username,
                        **(extra_details or {}),
                    },
                )
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось обновить heartbeat бота")

        await asyncio.sleep(30)


async def main() -> None:
    configure_logging("bot")

    token = settings.telegram_bot_token.strip()

    if not token:
        logger.error(
            "TELEGRAM_BOT_TOKEN не задан — бот не опрашивает Telegram"
        )

        while True:
            try:
                async with SessionLocal() as db:
                    await touch_heartbeat(
                        db,
                        "bot",
                        details={
                            "ok": False,
                            "error": "TELEGRAM_BOT_TOKEN не задан",
                        },
                    )
            except Exception:  # noqa: BLE001
                logger.exception("Не удалось обновить heartbeat бота")

            await asyncio.sleep(30)

    # Прокси: TELEGRAM_PROXY, затем HTTPS_PROXY / HTTP_PROXY / ALL_PROXY.
    proxy_url = resolve_telegram_proxy()

    if proxy_url:
        logger.info("Telegram proxy enabled: %s", mask_proxy_url(proxy_url))
    else:
        logger.warning("TELEGRAM_PROXY/HTTPS_PROXY не заданы — бот работает без прокси")

    connectivity = await check_telegram_connectivity(token=token, proxy_url=proxy_url)
    if connectivity.ok and connectivity.status == "ok":
        logger.info(
            "Telegram API доступен%s: @%s (%s мс)",
            f" через прокси {connectivity.proxy}" if connectivity.proxy else "",
            connectivity.bot_username or settings.telegram_bot_username,
            connectivity.latency_ms,
        )
    else:
        logger.error(
            "Telegram API недоступен (статус %s): %s. Проверьте TELEGRAM_PROXY/HTTPS_PROXY, "
            "контейнер ap-proxy и VPN/исходящий прокси хоста.",
            connectivity.status,
            connectivity.detail,
        )

    bot = create_telegram_bot(token, proxy_url)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)

    heartbeat = asyncio.create_task(
        heartbeat_loop(
            {
                "telegram_ok": connectivity.ok,
                "telegram_status": connectivity.status,
                "telegram_proxy": connectivity.proxy,
            }
        )
    )

    try:
        logger.info("Telegram bot starting...")

        await dispatcher.start_polling(bot)

    finally:
        heartbeat.cancel()

        try:
            await heartbeat
        except asyncio.CancelledError:
            pass

        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
