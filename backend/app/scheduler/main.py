from __future__ import annotations

import asyncio
import logging
import os
import signal
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings
from app.core.logging import configure_logging
from app.core.timeutils import now_utc
from app.db import SessionLocal
from app.services.calendar_sync import CalendarGateway, build_google_calendar_gateway
from app.services.jobs import run_tick, touch_heartbeat

logger = logging.getLogger("app.scheduler")


class AiogramSender:
    """Отправка через тот же единственный «Офис-бот», без polling в процессе планировщика."""

    def __init__(self, token: str, proxy_url: str | None = None):
        from aiogram import Bot
        from aiogram.client.session.aiohttp import AiohttpSession

        if proxy_url is None:
            proxy_url = os.getenv("TELEGRAM_PROXY", "").strip()
        self.bot = Bot(token=token, session=AiohttpSession(proxy=proxy_url or None))

    async def send(self, chat_id: int, text: str) -> int:
        message = await self.bot.send_message(chat_id=chat_id, text=text)
        return message.message_id

    async def close(self) -> None:
        await self.bot.session.close()


async def main() -> None:
    configure_logging("scheduler")
    token = settings.telegram_bot_token.strip()
    proxy_url = os.getenv("TELEGRAM_PROXY", "").strip()
    if proxy_url:
        logger.info("Telegram proxy enabled: %s", proxy_url)
    else:
        logger.warning("TELEGRAM_PROXY не задан — scheduler работает без прокси")
    sender: AiogramSender | None = AiogramSender(token, proxy_url) if token else None
    gateway: CalendarGateway | None = None
    try:
        gateway = await asyncio.to_thread(build_google_calendar_gateway)
    except Exception:  # noqa: BLE001
        logger.exception("Не удалось инициализировать Google Calendar; повторы каждые 10 минут")
    lock = asyncio.Lock()

    async def tick_job() -> None:
        if lock.locked():
            return
        async with lock:
            try:
                summary = await run_tick(sender=sender, gateway=gateway)
                async with SessionLocal() as db:
                    await touch_heartbeat(db, "scheduler", details={"last_tick": summary, "ok": True})
                logger.info("Фоновый проход завершён: %s", summary)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Ошибка фонового прохода")
                try:
                    async with SessionLocal() as db:
                        await touch_heartbeat(
                            db,
                            "scheduler",
                            now=now_utc(),
                            details={"ok": False, "error": str(exc)[:300]},
                        )
                except Exception:  # noqa: BLE001
                    logger.exception("Не удалось записать heartbeat")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass

    scheduler = AsyncIOScheduler(timezone=ZoneInfo(settings.company_timezone))
    scheduler.add_job(
        tick_job,
        IntervalTrigger(seconds=settings.scheduler_tick_seconds),
        id="office_tick",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    # Сразу после старта догоняем всё, что могло пропуститься во время простоя.
    await tick_job()
    try:
        await stop.wait()
    finally:
        scheduler.shutdown(wait=False)
        if sender is not None:
            await sender.close()


if __name__ == "__main__":
    asyncio.run(main())
