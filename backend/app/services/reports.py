from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import (
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_NOT_DONE,
)
from app.core.errors import ApiError
from app.core.timeutils import day_month
from app.models import Cleaning, CleaningItem, CleaningTemplate, Executor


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
    completed = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.date >= start,
                Cleaning.date <= end,
                Cleaning.status == STATUS_COMPLETED,
            )
            .order_by(Cleaning.date, Cleaning.start_time, Cleaning.id)
        )
    ).scalars().all()
    rows: list[dict] = []
    if completed:
        ids = [c.id for c in completed]
        item_rows = (
            await db.execute(
                select(CleaningItem).where(CleaningItem.cleaning_id.in_(ids))
            )
        ).scalars().all()
        items_by_cleaning: dict[int, list[CleaningItem]] = {}
        for item in item_rows:
            items_by_cleaning.setdefault(item.cleaning_id, []).append(item)
        template_ids = {c.template_id for c in completed}
        executor_ids = {c.executor_id for c in completed if c.executor_id is not None}
        templates = {
            t.id: t.name
            for t in (
                await db.execute(
                    select(CleaningTemplate).where(CleaningTemplate.id.in_(template_ids))
                )
            ).scalars().all()
        }
        executors = {
            e.id: e.name
            for e in (
                await db.execute(select(Executor).where(Executor.id.in_(executor_ids)))
            ).scalars().all()
        } if executor_ids else {}
        for cleaning in completed:
            items = items_by_cleaning.get(cleaning.id, [])
            missed_items = [item for item in items if not item.is_checked]
            total = len(items)
            missed = len(missed_items)
            if total == 0 or missed == 0:
                continue
            percent = _round_percent(missed, total)
            executor_name = (
                executors.get(cleaning.executor_id) if cleaning.executor_id is not None else None
            )
            template_name = templates.get(cleaning.template_id)
            time_label = cleaning.start_time.strftime("%H:%M")
            text = (
                f"{day_month(cleaning.date)}, {time_label} · {cleaning.place} · "
                f"{template_name or 'Шаблон'} · {executor_name or 'Исполнитель не назначен'} · "
                f"{missed} из {total} · {percent} %"
            )
            rows.append(
                {
                    "cleaning_id": cleaning.id,
                    "date": cleaning.date.isoformat(),
                    "date_label": day_month(cleaning.date),
                    "start_time": time_label,
                    "place": cleaning.place,
                    "template_name": template_name,
                    "executor_name": executor_name,
                    "missed_count": missed,
                    "total_count": total,
                    "percent": percent,
                    "missed_items": [
                        {"zone_name": item.zone_name, "item_name": item.item_name}
                        for item in missed_items
                    ],
                    "text": text,
                }
            )
    rows.sort(
        key=lambda r: (-r["percent"], -r["missed_count"], r["date"], r["start_time"], r["cleaning_id"])
    )
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "days": days,
        "completed": counts.get(STATUS_COMPLETED, 0),
        "not_done": counts.get(STATUS_NOT_DONE, 0),
        "cancelled": counts.get(STATUS_CANCELLED, 0),
        "rows": rows,
    }
