from __future__ import annotations

import asyncio
import logging
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramConflictError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.config import settings
from app.core.logging import configure_logging
from app.db import SessionLocal
from app.services import bot_login
from app.services.bot_actions import handle_bot_start, handle_bot_text
from app.services.jobs import touch_heartbeat

logger = logging.getLogger("app.bot")
router = Router()
TELEGRAM_CONFLICT_MESSAGE = (
    "Бот с этим токеном уже запущен в другом месте. "
    "Остановите другой экземпляр бота или укажите другой TELEGRAM_BOT_TOKEN."
)


@router.message(CommandStart())
async def on_start(message: Message, command: CommandObject) -> None:
    if message.from_user is None:
        return

    payload = (command.args or "").strip()
    if payload.startswith(bot_login.LOGIN_PREFIX):
        code = payload[len(bot_login.LOGIN_PREFIX):]
        button = InlineKeyboardButton(text="Да, это я", callback_data="login:" + code)
        await message.answer(
            "Войти на сайт под вашим аккаунтом?\n"
            "Нажимайте, только если вы сами сейчас начали вход. "
            "Если ссылку вам кто-то прислал, ничего не нажимайте.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
        )
        return

    async with SessionLocal() as db:
        reply = await handle_bot_start(
            db,
            command.args or "",
            message.from_user.id,
            message.chat.id,
            message.from_user.username,
        )

    await message.answer(reply)


@router.callback_query(F.data.startswith("login:"))
async def on_login_confirm(callback: CallbackQuery) -> None:
    code = callback.data.removeprefix("login:")
    telegram_chat_id = callback.message.chat.id if callback.message else callback.from_user.id
    async with SessionLocal() as db:
        ok = await bot_login.confirm(
            db,
            code,
            callback.from_user.id,
            callback.from_user.username,
            telegram_chat_id,
        )

    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "Готово, вернитесь на сайт." if ok else bot_login.MSG_EXPIRED
        )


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


async def start_polling(dispatcher: Dispatcher, bot: Bot) -> None:
    """Запустить polling и объяснить конфликт второго экземпляра с тем же токеном."""
    try:
        await dispatcher.start_polling(bot)
    except TelegramConflictError:
        logger.error(TELEGRAM_CONFLICT_MESSAGE)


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

        await start_polling(dispatcher, bot)

    finally:
        heartbeat.cancel()

        try:
            await heartbeat
        except asyncio.CancelledError:
            pass

        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
