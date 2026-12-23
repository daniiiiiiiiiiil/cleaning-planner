from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import (
    COLOR_BLUE,
    COLOR_GREEN,
    COLOR_GREY,
    COLOR_RED,
    COLOR_YELLOW,
    MSG_CANCELLED_TODAY,
    MSG_CONFLICT,
    MSG_LINK_REVOKED,
    MSG_NOTHING_TODAY,
    ROLE_CLEANING,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_IN_PROGRESS,
    STATUS_LABELS,
    STATUS_NOT_DONE,
    STATUS_PLANNED,
)
from app.core.errors import ApiError
from app.core.timeutils import (
    checked_label,
    completion_label,
    correction_label,
    day_month,
    local_today,
    now_utc,
    people_after,
)
from app.core.validation import clean_text
from app.models import (
    Cleaning,
    CleaningItem,
    CleaningTemplate,
    Executor,
    ExecutorAccessLink,
    TemplateItem,
    TemplateZone,
    User,
)
from app.services.access_links import find_link_by_token
from app.services.notifications import notification_stats


@dataclass(slots=True)
class Actor:
    kind: str  # staff | executor
    user: User | None = None
    roles: list[str] = field(default_factory=list)
    executor: Executor | None = None

    @property
    def name(self) -> str:
        if self.kind == "staff" and self.user is not None:
            return self.user.full_name
        if self.executor is not None:
            return self.executor.name
        return ""

    @property
    def is_responsible(self) -> bool:
        return self.kind == "staff" and ROLE_CLEANING in (self.roles or [])


async def get_cleaning(db: AsyncSession, cleaning_id: int, *, lock: bool = False) -> Cleaning:
    stmt = select(Cleaning).where(Cleaning.id == cleaning_id)
    if lock:
        stmt = stmt.with_for_update()
    cleaning = (await db.execute(stmt)).scalar_one_or_none()
    if cleaning is None:
        raise ApiError(404, "Уборка не найдена.")
    return cleaning


async def create_snapshot(db: AsyncSession, cleaning: Cleaning, now: datetime | None = None) -> None:
    """Копия шаблона для уборки. Вызывается в 00:00 дня или сразу при назначении на сегодня."""
    if cleaning.checklist_created_at is not None:
        return
    now = now or now_utc()
    zones = (
        await db.execute(
            select(TemplateZone)
            .where(TemplateZone.template_id == cleaning.template_id)
            .order_by(TemplateZone.position, TemplateZone.id)
        )
    ).scalars().all()
    items = (
        await db.execute(
            select(TemplateItem)
            .join(TemplateZone, TemplateZone.id == TemplateItem.zone_id)
            .where(TemplateZone.template_id == cleaning.template_id)
            .order_by(TemplateItem.zone_id, TemplateItem.position, TemplateItem.id)
        )
    ).scalars().all()
    by_zone: dict[int, list[TemplateItem]] = {}
    for item in items:
        by_zone.setdefault(item.zone_id, []).append(item)
    for zone in zones:
        for item in by_zone.get(zone.id, []):
            db.add(
                CleaningItem(
                    cleaning_id=cleaning.id,
                    zone_name=zone.name,
                    item_name=item.name,
                    zone_position=zone.position,
                    item_position=item.position,
                    created_at=now,
                )
            )
    cleaning.checklist_created_at = now
    await db.flush()


async def ensure_today_snapshot(db: AsyncSession, cleaning: Cleaning, now: datetime | None = None) -> None:
    """Подстраховка на случай, если фоновая задача ещё не успела создать снимок."""
    now = now or now_utc()
    if (
        cleaning.checklist_created_at is None
        and cleaning.date == local_today()
        and cleaning.status in (STATUS_PLANNED, STATUS_IN_PROGRESS)
    ):
        await create_snapshot(db, cleaning, now)
        await db.commit()


async def load_item_counts(db: AsyncSession, ids: list[int]) -> dict[int, tuple[int, int]]:
    if not ids:
        return {}
    checked_sum = func.coalesce(
        func.sum(case((CleaningItem.is_checked.is_(True), 1), else_=0)), 0
    )
    rows = (
        await db.execute(
            select(CleaningItem.cleaning_id, func.count(CleaningItem.id), checked_sum)
            .where(CleaningItem.cleaning_id.in_(ids))
            .group_by(CleaningItem.cleaning_id)
        )
    ).all()
    return {int(cid): (int(total or 0), int(done or 0)) for cid, total, done in rows}


def status_color(status: str, total: int, done: int) -> str:
    if status == STATUS_COMPLETED:
        return COLOR_GREEN if total > 0 and done == total else (COLOR_GREEN if total == 0 else COLOR_YELLOW)
    if status == STATUS_NOT_DONE:
        return COLOR_RED
    if status == STATUS_CANCELLED:
        return COLOR_GREY
    return COLOR_BLUE


def _summary_base(
    cleaning: Cleaning,
    executor: Executor | None,
    template: CleaningTemplate | None,
    total: int,
    done: int,
    stats: dict,
) -> dict:
    today = local_today()
    failed_count = stats.get("reminder_failed_count", 0)
    executor_failed = bool(stats.get("executor_notification_failed", False))
    return {
        "id": cleaning.id,
        "date": cleaning.date.isoformat(),
        "date_label": day_month(cleaning.date),
        "start_time": cleaning.start_time.strftime("%H:%M"),
        "place": cleaning.place,
        "template_id": cleaning.template_id,
        "template_name": template.name if template is not None else None,
        "template": (
            {"id": template.id, "name": template.name} if template is not None else None
        ),
        "status": cleaning.status,
        "status_label": STATUS_LABELS.get(cleaning.status, cleaning.status),
        "color": status_color(cleaning.status, total, done),
        "executor": (
            {"id": executor.id, "name": executor.name, "is_revoked": executor.is_revoked}
            if executor is not None
            else None
        ),
        "executor_unassigned": executor is None,
        "executor_overridden": cleaning.executor_overridden,
        "origin": cleaning.origin,
        "repeat_managed": cleaning.repeat_managed,
        "repeat_id": cleaning.repeat_id,
        "hidden_from_schedule": cleaning.hidden_from_schedule,
        "calendar_state": cleaning.calendar_state,
        "calendar_label": "В календаре" if cleaning.calendar_state == "synced" else "Не синхронизировано",
        "reminder_failed_count": failed_count,
        "reminder_failed_text": (
            f"Напоминание не дошло до {failed_count} {people_after(failed_count)}" if failed_count else None
        ),
        "executor_notification_failed": executor_failed,
        "executor_notification_failed_text": "Уведомление исполнителю не дошло" if executor_failed else None,
        "items_total": total,
        "items_done": done,
        "has_missing": total > 0 and done < total,
        "is_today": cleaning.date == today,
        "version": cleaning.version,
        "completion_type": cleaning.completion_type,
        "completed_label": completion_label(cleaning.completion_type, cleaning.completed_at),
        "checklist_created_at": cleaning.checklist_created_at.isoformat()
        if cleaning.checklist_created_at
        else None,
    }


async def serialize_summaries(db: AsyncSession, cleanings: list[Cleaning]) -> list[dict]:
    if not cleanings:
        return []
    ids = [c.id for c in cleanings]
    counts = await load_item_counts(db, ids)
    executor_ids = {c.executor_id for c in cleanings if c.executor_id is not None}
    executors: dict[int, Executor] = {}
    if executor_ids:
        rows = (await db.execute(select(Executor).where(Executor.id.in_(executor_ids)))).scalars().all()
        executors = {e.id: e for e in rows}
    template_ids = {c.template_id for c in cleanings}
    templates: dict[int, CleaningTemplate] = {}
    if template_ids:
        rows = (
            await db.execute(
                select(CleaningTemplate).where(CleaningTemplate.id.in_(template_ids))
            )
        ).scalars().all()
        templates = {t.id: t for t in rows}
    stats = await notification_stats(db, cleanings)
    result = []
    for cleaning in cleanings:
        total, done = counts.get(cleaning.id, (0, 0))
        result.append(
            _summary_base(
                cleaning,
                executors.get(cleaning.executor_id) if cleaning.executor_id else None,
                templates.get(cleaning.template_id),
                total,
                done,
                stats.get(cleaning.id, {}),
            )
        )
    return result


async def serialize_summary(db: AsyncSession, cleaning: Cleaning) -> dict:
    return (await serialize_summaries(db, [cleaning]))[0]


def _serialize_item(item: CleaningItem, cleaning_date: date) -> dict:
    return {
        "id": item.id,
        "zone_name": item.zone_name,
        "item_name": item.item_name,
        "item_position": item.item_position,
        "is_checked": item.is_checked,
        "checked_by_name": item.checked_by_name,
        "checked_at": item.checked_at.isoformat() if item.checked_at else None,
        "checked_label": checked_label(item.checked_by_name or "", item.checked_at, cleaning_date)
        if item.checked_by_name
        else None,
        "comment": item.comment,
        "comment_by_name": item.comment_by_name,
        "corrected_label": correction_label(item.corrected_by_name or "", item.corrected_at)
        if item.corrected_by_name
        else None,
        "version": item.version,
    }


async def get_detail(db: AsyncSession, cleaning: Cleaning, actor: Actor | None = None) -> dict:
    await ensure_today_snapshot(db, cleaning)
    items = (
        await db.execute(
            select(CleaningItem)
            .where(CleaningItem.cleaning_id == cleaning.id)
            .order_by(CleaningItem.zone_position, CleaningItem.zone_name, CleaningItem.item_position, CleaningItem.id)
        )
    ).scalars().all()
    summary = await serialize_summary(db, cleaning)
    zones: list[dict] = []
    index: dict[str, dict] = {}
    for item in items:
        zone = index.get(item.zone_name)
        if zone is None:
            zone = {"name": item.zone_name, "items": []}
            index[item.zone_name] = zone
            zones.append(zone)
        zone["items"].append(_serialize_item(item, cleaning.date))
    is_preview = False
    if not items and cleaning.checklist_created_at is None:
        # До 00:00 дня уборки снимок ещё не создан. Карточка всё равно показывает,
        # что нужно сделать, по текущему шаблону (редактировать пункты нельзя).
        from app.services import template as template_service

        template = await template_service.get_template(db, cleaning.template_id)
        for template_zone in template["zones"]:
            preview_zone = {"name": template_zone["name"], "items": []}
            for template_item in template_zone["items"]:
                preview_zone["items"].append(
                    {
                        "id": -template_item["id"],
                        "zone_name": template_zone["name"],
                        "item_name": template_item["name"],
                        "item_position": template_item["position"],
                        "is_checked": False,
                        "checked_by_name": None,
                        "checked_at": None,
                        "checked_label": None,
                        "comment": None,
                        "comment_by_name": None,
                        "corrected_label": None,
                        "version": 0,
                    }
                )
            zones.append(preview_zone)
        is_preview = bool(zones)
    can_edit = False
    can_correct = False
    if actor is not None:
        if actor.kind == "staff":
            can_edit = actor.is_responsible and cleaning.date == local_today() and cleaning.status in (
                STATUS_PLANNED,
                STATUS_IN_PROGRESS,
            )
            can_correct = actor.is_responsible and cleaning.status == STATUS_COMPLETED
        elif actor.kind == "executor":
            can_edit = cleaning.date == local_today() and cleaning.status in (
                STATUS_PLANNED,
                STATUS_IN_PROGRESS,
            )
    summary.update(
        {
            "items": [it for z in zones for it in z["items"]],
            "zones": zones,
            "can_edit": can_edit,
            "can_complete": can_edit,
            "can_correct": can_correct,
            "counts": {
                "done": sum(1 for it in items if it.is_checked),
                "total": len(items) or sum(len(zone["items"]) for zone in zones),
            },
            "is_preview": is_preview,
        }
    )
    return summary


def _actor_name(actor: Actor) -> str:
    return actor.name


async def _check_common_edit(cleaning: Cleaning, actor: Actor, now: datetime) -> str:
    """Возвращает режим: normal | correction. Бросает ApiError при запрете."""
    today = local_today()
    if actor.kind == "executor":
        if cleaning.date != today:
            raise ApiError(409, "Отметки доступны только в день уборки.")
        if cleaning.status not in (STATUS_PLANNED, STATUS_IN_PROGRESS):
            raise ApiError(409, "Уборка уже завершена или отменена.")
        return "normal"
    if not actor.is_responsible:
        raise ApiError(403, "Отмечать пункты может только ответственный за уборку.")
    if cleaning.status == STATUS_COMPLETED:
        return "correction"
    if cleaning.status in (STATUS_NOT_DONE, STATUS_CANCELLED):
        raise ApiError(409, "Эту уборку исправить нельзя.")
    if cleaning.date != today:
        raise ApiError(409, "Отмечать пункты можно только в день уборки.")
    return "normal"


async def update_item(
    db: AsyncSession,
    cleaning_id: int,
    item_id: int,
    *,
    expected_version: int,
    actor: Actor,
    checked: bool | None = None,
    comment_provided: bool = False,
    comment: str | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or now_utc()
    cleaning = await get_cleaning(db, cleaning_id, lock=True)
    mode = await _check_common_edit(cleaning, actor, now)
    item = (
        await db.execute(
            select(CleaningItem)
            .where(CleaningItem.id == item_id, CleaningItem.cleaning_id == cleaning.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if item is None:
        raise ApiError(404, "Пункт чек-листа не найден.")
    if item.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)

    new_checked = item.is_checked if checked is None else bool(checked)
    new_comment = item.comment
    if comment_provided:
        new_comment = clean_text(comment)
        if len(new_comment) > 300:
            raise ApiError(422, "Комментарий: не больше 300 символов")
        if not new_comment:
            new_comment = None

    checked_changed = new_checked != item.is_checked
    comment_changed = (new_comment or None) != (item.comment or None)
    if not checked_changed and not comment_changed:
        return await get_detail(db, cleaning, actor)

    actor_name = _actor_name(actor)
    if mode == "normal":
        if checked_changed:
            if new_checked:
                item.is_checked = True
                item.checked_by_name = actor_name
                item.checked_at = now
                if actor.kind == "staff":
                    from app.core.constants import ROLE_CLEANING  # noqa: F401

                    item.checked_by_user_id = actor.user.id
                    item.checked_by_executor_id = None
                else:
                    item.checked_by_executor_id = actor.executor.id
                    item.checked_by_user_id = None
            else:
                item.is_checked = False
                item.checked_by_name = None
                item.checked_by_user_id = None
                item.checked_by_executor_id = None
                item.checked_at = None
        if comment_changed:
            item.comment = new_comment
            if new_comment:
                item.comment_by_name = actor_name
                item.comment_at = now
            else:
                item.comment_by_name = None
                item.comment_at = None
        if cleaning.status == STATUS_PLANNED and (item.is_checked or item.comment):
            cleaning.status = STATUS_IN_PROGRESS
            cleaning.updated_at = now
        item.version += 1
        item.updated_at = now
        await db.commit()
        return await get_detail(db, cleaning, actor)

    # correction: только ответственный, только завершённая уборка
    if actor.kind != "staff" or not actor.is_responsible:
        raise ApiError(403, "Исправлять завершённую уборку может только ответственный.")
    if checked_changed:
        item.is_checked = new_checked
        if new_checked and item.checked_by_name is None:
            item.checked_by_name = actor_name
            item.checked_by_user_id = actor.user.id
            item.checked_by_executor_id = None
            item.checked_at = now
        # при снятии галочки прежние автор и время сохраняются
    if comment_changed:
        item.comment = new_comment
        item.comment_by_name = actor_name
        item.comment_at = now
    item.corrected_by_name = actor_name
    item.corrected_by_user_id = actor.user.id
    item.corrected_at = now
    item.version += 1
    item.updated_at = now
    await db.commit()
    return await get_detail(db, cleaning, actor)


async def complete_cleaning(
    db: AsyncSession,
    cleaning_id: int,
    *,
    expected_version: int,
    actor: Actor,
    now: datetime | None = None,
) -> dict:
    now = now or now_utc()
    cleaning = await get_cleaning(db, cleaning_id, lock=True)
    if cleaning.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    await _check_common_edit(cleaning, actor, now)
    if actor.kind == "staff" and not actor.is_responsible:
        raise ApiError(403, "Завершать уборку может исполнитель или ответственный.")
    if cleaning.date != local_today() or cleaning.status not in (STATUS_PLANNED, STATUS_IN_PROGRESS):
        raise ApiError(409, "Завершить можно только сегодняшнюю незавершённую уборку.")
    await ensure_today_snapshot(db, cleaning, now)
    cleaning.status = STATUS_COMPLETED
    cleaning.completed_at = now
    cleaning.completion_type = "manual"
    cleaning.updated_at = now
    cleaning.version += 1
    await db.commit()
    return await get_detail(db, cleaning, actor)


async def get_executor_link_view(
    db: AsyncSession, raw_token: str, *, now: datetime | None = None
) -> dict:
    """Публичный просмотр персональной ссылки исполнителя."""
    now = now or now_utc()
    today = local_today()
    link = await find_link_by_token(db, raw_token)
    revoked_result = {"state": "revoked", "message": MSG_LINK_REVOKED}
    if link is None or link.revoked_at is not None:
        return revoked_result
    executor = await db.get(Executor, link.executor_id)
    cleaning = await db.get(Cleaning, link.cleaning_id)
    if (
        executor is None
        or cleaning is None
        or executor.is_revoked
        or cleaning.executor_id != link.executor_id
        or cleaning.status == STATUS_CANCELLED
        and cleaning.date == today
    ):
        if (
            cleaning is not None
            and cleaning.date == today
            and cleaning.status == STATUS_CANCELLED
            and executor is not None
            and not executor.is_revoked
            and link.revoked_at is None
            and cleaning.executor_id == link.executor_id
        ):
            return {"state": "cancelled", "message": MSG_CANCELLED_TODAY}
        return revoked_result
    if cleaning.date == today and cleaning.status in (
        STATUS_PLANNED,
        STATUS_IN_PROGRESS,
        STATUS_COMPLETED,
    ):
        actor = Actor(kind="executor", executor=executor)
        detail = await get_detail(db, cleaning, actor)
        detail["state"] = "checklist"
        return detail
    # Любой другой день (или отменённая не сегодняшняя уборка) — вместо чек-листа текст.
    nearest = (
        await db.execute(
            select(Cleaning)
            .where(
                Cleaning.executor_id == executor.id,
                Cleaning.date >= today,
                Cleaning.status.in_([STATUS_PLANNED, STATUS_IN_PROGRESS]),
            )
            .order_by(Cleaning.date, Cleaning.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    message = MSG_NOTHING_TODAY
    if nearest is not None:
        message = f"{MSG_NOTHING_TODAY} Ближайшая — {day_month(nearest.date)}"
    return {"state": "message", "message": message}


async def _validate_executor_link_for_write(
    db: AsyncSession, raw_token: str, now: datetime
) -> tuple[Executor, Cleaning, ExecutorAccessLink]:
    link = await find_link_by_token(db, raw_token)
    if link is None or link.revoked_at is not None:
        raise ApiError(410, MSG_LINK_REVOKED)
    executor = await db.get(Executor, link.executor_id)
    cleaning = await db.get(Cleaning, link.cleaning_id)
    if (
        executor is None
        or cleaning is None
        or executor.is_revoked
        or cleaning.executor_id != link.executor_id
    ):
        raise ApiError(410, MSG_LINK_REVOKED)
    if cleaning.date == local_today() and cleaning.status == STATUS_CANCELLED:
        raise ApiError(409, MSG_CANCELLED_TODAY)
    if cleaning.date != local_today():
        raise ApiError(409, "Отметки доступны только в день уборки.")
    if cleaning.status not in (STATUS_PLANNED, STATUS_IN_PROGRESS):
        raise ApiError(409, "Уборка уже завершена или отменена.")
    return executor, cleaning, link


async def update_item_via_link(
    db: AsyncSession,
    raw_token: str,
    item_id: int,
    *,
    expected_version: int,
    checked: bool | None = None,
    comment_provided: bool = False,
    comment: str | None = None,
    now: datetime | None = None,
) -> dict:
    now = now or now_utc()
    executor, cleaning, _ = await _validate_executor_link_for_write(db, raw_token, now)
    actor = Actor(kind="executor", executor=executor)
    detail = await update_item(
        db,
        cleaning.id,
        item_id,
        expected_version=expected_version,
        actor=actor,
        checked=checked,
        comment_provided=comment_provided,
        comment=comment,
        now=now,
    )
    detail["state"] = "checklist"
    return detail


async def complete_via_link(
    db: AsyncSession, raw_token: str, *, expected_version: int, now: datetime | None = None
) -> dict:
    now = now or now_utc()
    executor, cleaning, _ = await _validate_executor_link_for_write(db, raw_token, now)
    actor = Actor(kind="executor", executor=executor)
    detail = await complete_cleaning(
        db, cleaning.id, expected_version=expected_version, actor=actor, now=now
    )
    detail["state"] = "checklist"
    return detail


async def get_cleaning_detail_as_staff(
    db: AsyncSession, cleaning_id: int, user, roles: list[str]
) -> dict:
    cleaning = await get_cleaning(db, cleaning_id)
    actor = Actor(kind="staff", user=user, roles=roles)
    return await get_detail(db, cleaning, actor)


async def get_history_range(db: AsyncSession, start: date, end: date) -> list[dict]:
    """Все уборки за диапазон: на одну дату их может быть несколько."""
    rows = (
        await db.execute(
            select(Cleaning)
            .where(Cleaning.date >= start, Cleaning.date <= end)
            .order_by(Cleaning.date, Cleaning.id)
        )
    ).scalars().all()
    return await serialize_summaries(db, list(rows))


def day_color_from_summaries(items: list[dict]) -> str:
    """Цвет дня по приоритету: красный → жёлтый → синий → зелёный; серый только все отменены."""
    if not items:
        return COLOR_GREY
    if all(item["status"] == STATUS_CANCELLED for item in items):
        return COLOR_GREY
    if any(item["status"] == STATUS_NOT_DONE for item in items):
        return COLOR_RED
    if any(
        item["status"] == STATUS_COMPLETED and item["items_total"] > 0 and item["items_done"] < item["items_total"]
        for item in items
    ):
        return COLOR_YELLOW
    if any(item["status"] in (STATUS_PLANNED, STATUS_IN_PROGRESS) for item in items):
        return COLOR_BLUE
    return COLOR_GREEN


async def get_day_overview(db: AsyncSession, day: date) -> dict | None:
    rows = (
        await db.execute(
            select(Cleaning)
            .where(Cleaning.date == day)
            .order_by(Cleaning.start_time, Cleaning.id)
        )
    ).scalars().all()
    if not rows:
        return None
    summaries = await serialize_summaries(db, list(rows))
    return {
        "date": day.isoformat(),
        "date_label": day_month(day),
        "color": day_color_from_summaries(summaries),
        "cleanings": summaries,
    }


async def get_preferred_cleaning_for_date(db: AsyncSession, day: date) -> Cleaning | None:
    rows = (
        await db.execute(select(Cleaning).where(Cleaning.date == day).order_by(Cleaning.id))
    ).scalars().all()
    if not rows:
        return None
    active = [c for c in rows if c.status != STATUS_CANCELLED]
    if active:
        return active[-1]
    return max(rows, key=lambda c: c.id)
