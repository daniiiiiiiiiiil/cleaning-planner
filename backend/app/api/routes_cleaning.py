from __future__ import annotations

import calendar
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, get_auth, require_cleaning_responsible
from app.api.schemas import (
    CompleteIn,
    ExecutorSetIn,
    ItemUpdateIn,
    MoveIn,
    OneOffIn,
    RepeatCreateIn,
    ReminderSettingsIn,
    TemplateCreateIn,
    TemplateNameIn,
    TemplateRenameIn,
    TemplateReorderIn,
    VersionIn,
)
from app.core.errors import ApiError
from app.core.timeutils import local_today
from app.db import get_db
from app.services import template as template_service
from app.services.cleanings import (
    Actor,
    complete_cleaning,
    day_color_from_summaries,
    get_cleaning_detail_as_staff,
    get_day_overview,
    get_detail,
    get_history_range,
    update_item,
)
from app.services.executors import (
    create_executor_invitation,
    list_executors,
    reissue_executor,
    revoke_executor,
)
from app.services.reports import build_report, default_report_period
from app.services.schedule import (
    cancel_cleaning,
    create_one_off,
    create_repeat,
    list_repeats,
    get_dashboard,
    get_reminder_settings,
    get_schedule_overview,
    move_cleaning,
    serialize_reminder_settings,
    set_cleaning_executor,
    stop_repeat,
    update_reminder_settings,
)

router = APIRouter(prefix="/api", tags=["cleaning"])


# ---------------------------------------------------------------------------
# Шаблон (только «Ответственный за уборку»)
# ---------------------------------------------------------------------------


@router.get("/template")
async def template_get(
    template_id: int | None = Query(default=None),
    ctx: AuthContext = Depends(require_cleaning_responsible), db: AsyncSession = Depends(get_db)
):
    data = await template_service.get_template(db, template_id)
    await db.commit()
    return data


@router.get("/templates")
async def templates_list(
    ctx: AuthContext = Depends(require_cleaning_responsible), db: AsyncSession = Depends(get_db)
):
    data = await template_service.list_templates(db)
    await db.commit()
    return {"items": data}


@router.post("/templates")
async def template_create(
    payload: TemplateCreateIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.create_template(db, payload.name)


@router.patch("/templates/{template_id}")
async def template_rename(
    template_id: int,
    payload: TemplateRenameIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.rename_template(
        db, template_id, payload.name, payload.version
    )


@router.delete("/templates/{template_id}")
async def template_delete(
    template_id: int,
    version: int = Query(...),
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.delete_template(db, template_id, version)


@router.post("/template/zones")
async def template_add_zone(
    payload: TemplateNameIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.add_zone(
        db, payload.name, payload.version, template_id=payload.template_id
    )


@router.post("/template/zones/reorder")
async def template_reorder_zones(
    payload: TemplateReorderIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.reorder_zones(
        db, payload.ids, payload.version, template_id=payload.template_id
    )


@router.patch("/template/zones/{zone_id}")
async def template_rename_zone(
    zone_id: int,
    payload: TemplateNameIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.rename_zone(db, zone_id, payload.name, payload.version)


@router.delete("/template/zones/{zone_id}")
async def template_delete_zone(
    zone_id: int,
    version: int = Query(...),
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.delete_zone(db, zone_id, version)


@router.post("/template/zones/{zone_id}/items")
async def template_add_item(
    zone_id: int,
    payload: TemplateNameIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.add_item(db, zone_id, payload.name, payload.version)


@router.post("/template/zones/{zone_id}/items/reorder")
async def template_reorder_items(
    zone_id: int,
    payload: TemplateReorderIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.reorder_items(db, zone_id, payload.ids, payload.version)


@router.patch("/template/items/{item_id}")
async def template_rename_item(
    item_id: int,
    payload: TemplateNameIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.rename_item(db, item_id, payload.name, payload.version)


@router.delete("/template/items/{item_id}")
async def template_delete_item(
    item_id: int,
    version: int = Query(...),
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await template_service.delete_item(db, item_id, version)


# ---------------------------------------------------------------------------
# Расписание и настройки напоминания (только ответственный)
# ---------------------------------------------------------------------------


@router.get("/schedule")
async def schedule_get(
    ctx: AuthContext = Depends(require_cleaning_responsible), db: AsyncSession = Depends(get_db)
):
    data = await get_schedule_overview(db)
    await db.commit()
    return data


@router.post("/schedule/one-off")
async def schedule_one_off(
    payload: OneOffIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await create_one_off(
        db,
        day=payload.date,
        executor_id=payload.executor_id,
        actor_id=ctx.user.id,
        template_id=payload.template_id,
        start_time=payload.start_time,
        place=payload.place,
    )


@router.post("/repeats")
async def repeat_create(
    payload: RepeatCreateIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await create_repeat(
        db,
        executor_id=payload.executor_id,
        template_id=payload.template_id,
        weekdays=payload.weekdays,
        count=payload.count,
        start_time=payload.start_time,
        place=payload.place,
        actor_id=ctx.user.id,
    )


@router.get("/repeats")
async def repeats_list(
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return {"items": await list_repeats(db)}


@router.post("/repeats/{repeat_id}/stop")
async def repeat_stop(
    repeat_id: int,
    payload: VersionIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await stop_repeat(db, repeat_id, payload.version)


@router.post("/cleanings/{cleaning_id}/move")
async def cleaning_move(
    cleaning_id: int,
    payload: MoveIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await move_cleaning(db, cleaning_id, payload.date, payload.version)


@router.post("/cleanings/{cleaning_id}/cancel")
async def cleaning_cancel(
    cleaning_id: int,
    payload: VersionIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await cancel_cleaning(db, cleaning_id, payload.version)


@router.patch("/cleanings/{cleaning_id}/executor")
async def cleaning_set_executor(
    cleaning_id: int,
    payload: ExecutorSetIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await set_cleaning_executor(db, cleaning_id, payload.executor_id, payload.version)


@router.get("/reminder-settings")
async def reminder_settings_get(
    template_id: int | None = Query(default=None),
    ctx: AuthContext = Depends(require_cleaning_responsible), db: AsyncSession = Depends(get_db)
):
    row = await get_reminder_settings(db, template_id)
    await db.commit()
    return await serialize_reminder_settings(db, row)


@router.put("/reminder-settings")
async def reminder_settings_put(
    payload: ReminderSettingsIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await update_reminder_settings(
        db,
        text=payload.text,
        time_value=payload.time,
        expected_version=payload.version,
        template_id=payload.template_id,
        recipients_all=payload.recipients_all,
        recipient_ids=payload.recipient_ids,
    )


# ---------------------------------------------------------------------------
# Исполнители (управление — только ответственный)
# ---------------------------------------------------------------------------


@router.get("/executors")
async def executors_get(
    ctx: AuthContext = Depends(require_cleaning_responsible), db: AsyncSession = Depends(get_db)
):
    return {"items": await list_executors(db)}


@router.post("/executors/invitations")
async def executor_invitation_create(
    ctx: AuthContext = Depends(require_cleaning_responsible), db: AsyncSession = Depends(get_db)
):
    return await create_executor_invitation(db, ctx.user.id)


@router.post("/executors/{executor_id}/revoke")
async def executor_revoke(
    executor_id: int,
    payload: VersionIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await revoke_executor(db, executor_id, payload.version)


@router.post("/executors/{executor_id}/reissue")
async def executor_reissue(
    executor_id: int,
    payload: VersionIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    return await reissue_executor(db, executor_id, payload.version)


# ---------------------------------------------------------------------------
# Просмотр уборок, чек-лист, история, отчёт (любой активный сотрудник;
# изменения — только ответственный; исполнитель — через персональную ссылку)
# ---------------------------------------------------------------------------


@router.get("/dashboard")
async def dashboard(
    ctx: AuthContext = Depends(get_auth), db: AsyncSession = Depends(get_db)
):
    return await get_dashboard(db)


@router.get("/cleanings")
async def cleanings_range(
    start: date | None = None,
    end: date | None = None,
    ctx: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_db),
):
    today = local_today()
    if start is None or end is None:
        first = today.replace(day=1)
        last = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        start = start or first
        end = end or last
    if end < start:
        raise ApiError(422, "Период: дата окончания раньше даты начала")
    if (end - start).days > 400:
        raise ApiError(422, "Период: не больше 400 дней")
    items = await get_history_range(db, start, end)
    grouped: dict[str, list[dict]] = {}
    for item in items:
        grouped.setdefault(item["date"], []).append(item)
    days = [
        {
            "date": day,
            "color": day_color_from_summaries(day_items),
            "count": len(day_items),
            "cleanings": day_items,
        }
        for day, day_items in sorted(grouped.items())
    ]
    return {"start": start.isoformat(), "end": end.isoformat(), "items": items, "days": days}


@router.get("/cleanings/{cleaning_id}")
async def cleaning_detail(
    cleaning_id: int,
    ctx: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_db),
):
    return await get_cleaning_detail_as_staff(db, cleaning_id, ctx.user, ctx.roles)


@router.patch("/cleanings/{cleaning_id}/items/{item_id}")
async def cleaning_item_update(
    cleaning_id: int,
    item_id: int,
    payload: ItemUpdateIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    actor = Actor(kind="staff", user=ctx.user, roles=ctx.roles)
    return await update_item(
        db,
        cleaning_id,
        item_id,
        expected_version=payload.version,
        actor=actor,
        checked=payload.checked,
        comment_provided="comment" in payload.model_fields_set,
        comment=payload.comment,
    )


@router.post("/cleanings/{cleaning_id}/complete")
async def cleaning_complete(
    cleaning_id: int,
    payload: CompleteIn,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    actor = Actor(kind="staff", user=ctx.user, roles=ctx.roles)
    return await complete_cleaning(
        db, cleaning_id, expected_version=payload.version, actor=actor
    )


@router.get("/days/{day}")
async def cleaning_by_day(
    day: date,
    ctx: AuthContext = Depends(get_auth),
    db: AsyncSession = Depends(get_db),
):
    overview = await get_day_overview(db, day)
    if overview is None:
        raise ApiError(404, "В этот день уборки нет.")
    return overview


@router.get("/report")
async def report_get(
    start: date | None = None,
    end: date | None = None,
    ctx: AuthContext = Depends(require_cleaning_responsible),
    db: AsyncSession = Depends(get_db),
):
    default_start, default_end = default_report_period(local_today())
    return await build_report(db, start or default_start, end or default_end)
