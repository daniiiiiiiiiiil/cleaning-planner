from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.constants import ROLE_CLEANING
from app.core.errors import ApiError
from app.core.timeutils import now_utc
from app.core.validation import name_key, require_length
from app.services.template import ensure_default_template
from app.models import ReminderSettings, ScheduleSettings, User, UserRole
from app.services.users import count_role_holders

logger = logging.getLogger("app.bootstrap")


async def bootstrap(session: AsyncSession) -> None:
    """Идемпотентная начальная настройка: singleton-строки и первый администратор из .env."""
    default_template = await ensure_default_template(session)
    if await session.get(ScheduleSettings, 1) is None:
        session.add(
            ScheduleSettings(
                id=1,
                repeat_active=False,
                repeat_weekdays=[],
                default_executor_id=None,
                version=1,
            )
        )
    has_reminder = (
        await session.execute(
            select(ReminderSettings).where(ReminderSettings.template_id == default_template.id)
        )
    ).scalar_one_or_none()
    if has_reminder is None:
        session.add(
            ReminderSettings(
                template_id=default_template.id,
                text=None,
                time_minute=16 * 60,
                recipients_all=True,
                version=1,
            )
        )
    await session.flush()

    telegram_id = settings.initial_admin_telegram_id
    if telegram_id:
        existing = (
            await session.execute(select(User).where(User.telegram_user_id == telegram_id))
        ).scalar_one_or_none()
        if existing is not None:
            logger.info("Первый администратор уже создан (id=%s), не изменяем", existing.id)
        else:
            try:
                full_name = require_length(settings.initial_admin_full_name, "Имя", 2, 60)
            except ApiError:
                logger.warning("INITIAL_ADMIN_FULL_NAME не задан или неверен — администратор не создан")
            else:
                key = name_key(full_name)
                duplicate = (
                    await session.execute(select(User).where(User.name_key == key))
                ).scalar_one_or_none()
                if duplicate is not None:
                    raise RuntimeError(
                        "INITIAL_ADMIN_FULL_NAME совпадает с уже существующим сотрудником"
                    )
                user = User(
                    telegram_user_id=telegram_id,
                    full_name=full_name,
                    name_key=key,
                    is_enabled=bool(settings.initial_admin_enabled),
                    is_system_admin=bool(settings.initial_admin_is_system_admin),
                    created_at=now_utc(),
                    updated_at=now_utc(),
                )
                session.add(user)
                await session.flush()
                if (
                    settings.initial_admin_grant_cleaning_responsible
                    and await count_role_holders(session, ROLE_CLEANING) == 0
                ):
                    session.add(UserRole(user_id=user.id, role=ROLE_CLEANING, created_at=now_utc()))
                logger.info("Создан первый администратор из .env (id=%s)", user.id)
    await session.commit()


async def main() -> None:
    from app.core.logging import configure_logging
    from app.db import SessionLocal

    configure_logging("backend")
    async with SessionLocal() as session:
        await bootstrap(session)


if __name__ == "__main__":
    asyncio.run(main())
