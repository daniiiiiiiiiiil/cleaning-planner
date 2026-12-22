from __future__ import annotations

import asyncio
import logging
import signal
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings
from app.core.logging import configure_logging
from app.core.telegram_network import (
    check_telegram_connectivity,
    create_telegram_bot,
    mask_proxy_url,
    resolve_telegram_proxy,
)
from app.core.timeutils import now_utc
from app.db import SessionLocal
from app.services.calendar_sync import CalendarGateway, build_google_calendar_gateway
from app.services.jobs import run_tick, touch_heartbeat

logger = logging.getLogger("app.scheduler")


class AiogramSender:
    """Отправка через тот же единственный «Офис-бот», без polling в процессе планировщика."""

    def __init__(self, token: str, proxy_url: str | None = None):
        self.bot = create_telegram_bot(token, proxy_url)

    async def send(self, chat_id: int, text: str) -> int:
        message = await self.bot.send_message(chat_id=chat_id, text=text)
        return message.message_id

    async def close(self) -> None:
        await self.bot.session.close()


async def main() -> None:
    configure_logging("scheduler")
    token = settings.telegram_bot_token.strip()
    proxy_url = resolve_telegram_proxy()
    if proxy_url:
        logger.info("Telegram proxy enabled: %s", mask_proxy_url(proxy_url))
    telegram_details: dict = {
        "telegram_proxy": mask_proxy_url(proxy_url),
    }
    sender: AiogramSender | None = None
    if token:
        connectivity = await check_telegram_connectivity(token=token, proxy_url=proxy_url)
        telegram_details.update(
            {"telegram_ok": connectivity.ok, "telegram_status": connectivity.status}
        )
        if connectivity.ok and connectivity.status == "ok":
            logger.info(
                "Telegram API доступен%s: @%s (%s мс)",
                f" через прокси {connectivity.proxy}" if connectivity.proxy else "",
                connectivity.bot_username or settings.telegram_bot_username,
                connectivity.latency_ms,
            )
        else:
            logger.error(
                "Telegram API недоступен для scheduler (статус %s): %s. "
                "Проверьте TELEGRAM_PROXY/HTTPS_PROXY и прокси.",
                connectivity.status,
                connectivity.detail,
            )
        sender = AiogramSender(token, proxy_url)
    else:
        logger.warning("TELEGRAM_BOT_TOKEN не задан — scheduler не отправляет уведомления")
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
                    await touch_heartbeat(
                        db,
                        "scheduler",
                        details={"last_tick": summary, "ok": True, **telegram_details},
                    )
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
