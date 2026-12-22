from __future__ import annotations

import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import Message

from app.config import settings
from app.core.logging import configure_logging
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


async def heartbeat_loop() -> None:
    while True:
        try:
            async with SessionLocal() as db:
                await touch_heartbeat(
                    db,
                    "bot",
                    details={
                        "username": settings.telegram_bot_username,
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

    # Получаем адрес HTTP-прокси из переменной окружения.
    proxy_url = os.getenv("TELEGRAM_PROXY", "").strip()

    if proxy_url:
        logger.info("Telegram proxy enabled: %s", proxy_url)
    else:
        logger.warning(
            "TELEGRAM_PROXY не задан — бот работает без прокси"
        )

    # Настраиваем HTTP-прокси непосредственно для aiogram.
    session = AiohttpSession(
        proxy=proxy_url or None,
    )

    bot = Bot(
        token=token,
        session=session,
    )

    dispatcher = Dispatcher()
    dispatcher.include_router(router)

    heartbeat = asyncio.create_task(heartbeat_loop())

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