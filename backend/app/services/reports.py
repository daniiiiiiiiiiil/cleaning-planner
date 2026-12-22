from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import (
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_NOT_DONE,
)
from app.core.errors import ApiError
from app.models import Cleaning, CleaningItem


def default_report_period(today: date) -> tuple[date, date]:
    return today - timedelta(days=29), today


def _round_percent(missed: int, total: int) -> int:
    value = Decimal(missed * 100) / Decimal(total)
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


async def build_report(db: AsyncSession, start: date, end: date) -> dict:
    if end < start:
        raise ApiError(422, "Период отчёта: от 1 до 366 дней")
    days = (end - start).days + 1
    if days < 1 or days > 366:
        raise ApiError(422, "Период отчёта: от 1 до 366 дней")
    counts_rows = (
        await db.execute(
            select(Cleaning.status, func.count(Cleaning.id))
            .where(Cleaning.date >= start, Cleaning.date <= end)
            .group_by(Cleaning.status)
        )
    ).all()
    counts = {status: int(count) for status, count in counts_rows}
    missed_expr = func.coalesce(
        func.sum(case((CleaningItem.is_checked.is_(False), 1), else_=0)), 0
    )
    rows = (
        await db.execute(
            select(
                CleaningItem.zone_name,
                CleaningItem.item_name,
                func.count(CleaningItem.id).label("total"),
                missed_expr.label("missed"),
            )
            .join(Cleaning, Cleaning.id == CleaningItem.cleaning_id)
            .where(
                Cleaning.status == STATUS_COMPLETED,
                Cleaning.date >= start,
                Cleaning.date <= end,
            )
            .group_by(CleaningItem.zone_name, CleaningItem.item_name)
            .having(missed_expr > 0)
        )
    ).all()
    items: list[dict] = []
    for zone_name, item_name, total, missed in rows:
        total_i = int(total)
        missed_i = int(missed)
        percent = _round_percent(missed_i, total_i) if total_i else 0
        items.append(
            {
                "zone_name": zone_name,
                "item_name": item_name,
                "missed_count": missed_i,
                "total_count": total_i,
                "percent": percent,
                "text": f"{zone_name} · {item_name} · {missed_i} из {total_i} · {percent} %",
            }
        )
    items.sort(key=lambda r: (-r["percent"], -r["missed_count"], r["zone_name"], r["item_name"]))
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "days": days,
        "completed": counts.get(STATUS_COMPLETED, 0),
        "not_done": counts.get(STATUS_NOT_DONE, 0),
        "cancelled": counts.get(STATUS_CANCELLED, 0),
        "rows": items,
    }
