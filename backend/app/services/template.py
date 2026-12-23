from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import MSG_CONFLICT
from app.core.errors import ApiError
from app.core.timeutils import now_utc
from app.core.validation import name_key, require_length
from app.models import CleaningTemplate, TemplateItem, TemplateZone

DEFAULT_TEMPLATE_NAME = "Основной"


async def ensure_default_template(db: AsyncSession) -> CleaningTemplate:
    template = (
        await db.execute(select(CleaningTemplate).order_by(CleaningTemplate.id).limit(1))
    ).scalar_one_or_none()
    if template is None:
        template = CleaningTemplate(
            name=DEFAULT_TEMPLATE_NAME, name_key=name_key(DEFAULT_TEMPLATE_NAME), version=1
        )
        db.add(template)
        await db.flush()
    return template


async def _get_template_row(db: AsyncSession, template_id: int | None) -> CleaningTemplate:
    if template_id is None:
        return await ensure_default_template(db)
    template = await db.get(CleaningTemplate, template_id)
    if template is None:
        raise ApiError(404, "Шаблон не найден.")
    return template


def _template_summary(template: CleaningTemplate, total_items: int) -> dict:
    return {
        "id": template.id,
        "name": template.name,
        "version": template.version,
        "total_items": total_items,
        "is_empty": total_items == 0,
    }


async def list_templates(db: AsyncSession) -> list[dict]:
    await ensure_default_template(db)
    rows = (await db.execute(select(CleaningTemplate).order_by(CleaningTemplate.id))).scalars().all()
    counts_rows = (
        await db.execute(
            select(TemplateZone.template_id, func.count(TemplateItem.id))
            .join(TemplateItem, TemplateItem.zone_id == TemplateZone.id)
            .group_by(TemplateZone.template_id)
        )
    ).all()
    counts = {int(tid): int(count) for tid, count in counts_rows}
    return [_template_summary(t, counts.get(t.id, 0)) for t in rows]


async def get_template(db: AsyncSession, template_id: int | None = None) -> dict:
    template = await _get_template_row(db, template_id)
    zones = (
        await db.execute(
            select(TemplateZone)
            .where(TemplateZone.template_id == template.id)
            .order_by(TemplateZone.position, TemplateZone.id)
        )
    ).scalars().all()
    items = (
        await db.execute(
            select(TemplateItem)
            .join(TemplateZone, TemplateZone.id == TemplateItem.zone_id)
            .where(TemplateZone.template_id == template.id)
            .order_by(TemplateItem.zone_id, TemplateItem.position, TemplateItem.id)
        )
    ).scalars().all()
    by_zone: dict[int, list[dict]] = {}
    for item in items:
        by_zone.setdefault(item.zone_id, []).append(
            {"id": item.id, "name": item.name, "position": item.position, "zone_id": item.zone_id}
        )
    zone_list = [
        {
            "id": z.id,
            "name": z.name,
            "position": z.position,
            "items": by_zone.get(z.id, []),
        }
        for z in zones
    ]
    total_items = sum(len(z["items"]) for z in zone_list)
    return {
        "id": template.id,
        "name": template.name,
        "version": template.version,
        "zones": zone_list,
        "total_items": total_items,
        "is_empty": total_items == 0,
    }


async def create_template(db: AsyncSession, name: str) -> dict:
    await ensure_default_template(db)
    cleaned = require_length(name, "Название шаблона", 2, 50)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(select(CleaningTemplate).where(CleaningTemplate.name_key == key))
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название шаблона: такой шаблон уже есть")
    template = CleaningTemplate(name=cleaned, name_key=key, version=1)
    db.add(template)
    await db.commit()
    await db.refresh(template)
    return await get_template(db, template.id)


async def rename_template(
    db: AsyncSession, template_id: int, name: str, expected_version: int
) -> dict:
    template = await _lock_template(db, template_id, expected_version)
    cleaned = require_length(name, "Название шаблона", 2, 50)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(
            select(CleaningTemplate).where(
                CleaningTemplate.name_key == key, CleaningTemplate.id != template.id
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название шаблона: такой шаблон уже есть")
    template.name = cleaned
    template.name_key = key
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def delete_template(db: AsyncSession, template_id: int, expected_version: int) -> dict:
    from app.models import Cleaning, CleaningRepeat

    template = await _lock_template(db, template_id, expected_version)
    total = int((await db.execute(select(func.count()).select_from(CleaningTemplate))).scalar_one())
    if total <= 1:
        raise ApiError(409, "Нельзя удалить единственный шаблон.")
    used = int(
        (
            await db.execute(
                select(func.count()).select_from(Cleaning).where(Cleaning.template_id == template.id)
            )
        ).scalar_one()
    ) + int(
        (
            await db.execute(
                select(func.count())
                .select_from(CleaningRepeat)
                .where(CleaningRepeat.template_id == template.id)
            )
        ).scalar_one()
    )
    if used:
        raise ApiError(409, "Шаблон уже используется в расписании — удалить нельзя.")
    from app.models import ReminderSettings

    await db.execute(delete(ReminderSettings).where(ReminderSettings.template_id == template.id))
    await db.delete(template)
    await db.commit()
    return {"ok": True, "id": template_id}


async def _lock_template(
    db: AsyncSession, template_id: int | None, expected_version: int
) -> CleaningTemplate:
    template = await _get_template_row(db, template_id)
    locked = (
        await db.execute(
            select(CleaningTemplate).where(CleaningTemplate.id == template.id).with_for_update()
        )
    ).scalar_one()
    if locked.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    return locked


def _bump(template: CleaningTemplate) -> None:
    template.version += 1
    template.updated_at = now_utc()


async def _get_zone(db: AsyncSession, zone_id: int) -> TemplateZone:
    zone = await db.get(TemplateZone, zone_id)
    if zone is None:
        raise ApiError(404, "Зона не найдена.")
    return zone


async def _get_item(db: AsyncSession, item_id: int) -> TemplateItem:
    item = await db.get(TemplateItem, item_id)
    if item is None:
        raise ApiError(404, "Пункт не найден.")
    return item


async def add_zone(
    db: AsyncSession, name: str, expected_version: int, template_id: int | None = None
) -> dict:
    template = await _lock_template(db, template_id, expected_version)
    cleaned = require_length(name, "Название зоны", 2, 50)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(
            select(TemplateZone).where(
                TemplateZone.template_id == template.id, TemplateZone.name_key == key
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название зоны: такая зона уже есть в шаблоне")
    max_pos = (
        await db.execute(
            select(func.coalesce(func.max(TemplateZone.position), -1)).where(
                TemplateZone.template_id == template.id
            )
        )
    ).scalar_one()
    db.add(
        TemplateZone(
            template_id=template.id, name=cleaned, name_key=key, position=int(max_pos) + 1
        )
    )
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def rename_zone(db: AsyncSession, zone_id: int, name: str, expected_version: int) -> dict:
    zone = await _get_zone(db, zone_id)
    template = await _lock_template(db, zone.template_id, expected_version)
    cleaned = require_length(name, "Название зоны", 2, 50)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(
            select(TemplateZone).where(
                TemplateZone.template_id == zone.template_id,
                TemplateZone.name_key == key,
                TemplateZone.id != zone.id,
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название зоны: такая зона уже есть в шаблоне")
    zone.name = cleaned
    zone.name_key = key
    zone.updated_at = now_utc()
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def delete_zone(db: AsyncSession, zone_id: int, expected_version: int) -> dict:
    zone = await _get_zone(db, zone_id)
    template = await _lock_template(db, zone.template_id, expected_version)
    await db.delete(zone)
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def reorder_zones(
    db: AsyncSession, ids: list[int], expected_version: int, template_id: int | None = None
) -> dict:
    template = await _lock_template(db, template_id, expected_version)
    zones = (
        await db.execute(select(TemplateZone).where(TemplateZone.template_id == template.id))
    ).scalars().all()
    current = {z.id for z in zones}
    if len(ids) != len(set(ids)) or set(ids) != current:
        raise ApiError(422, "Порядок зон не совпадает с текущим шаблоном.")
    by_id = {z.id: z for z in zones}
    for position, zone_id in enumerate(ids):
        by_id[zone_id].position = position
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def add_item(db: AsyncSession, zone_id: int, name: str, expected_version: int) -> dict:
    zone = await _get_zone(db, zone_id)
    template = await _lock_template(db, zone.template_id, expected_version)
    cleaned = require_length(name, "Название пункта", 2, 100)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(
            select(TemplateItem).where(TemplateItem.zone_id == zone_id, TemplateItem.name_key == key)
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название пункта: такой пункт уже есть в зоне")
    max_pos = (
        await db.execute(
            select(func.coalesce(func.max(TemplateItem.position), -1)).where(
                TemplateItem.zone_id == zone_id
            )
        )
    ).scalar_one()
    db.add(TemplateItem(zone_id=zone_id, name=cleaned, name_key=key, position=int(max_pos) + 1))
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def rename_item(db: AsyncSession, item_id: int, name: str, expected_version: int) -> dict:
    item = await _get_item(db, item_id)
    zone = await _get_zone(db, item.zone_id)
    template = await _lock_template(db, zone.template_id, expected_version)
    cleaned = require_length(name, "Название пункта", 2, 100)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(
            select(TemplateItem).where(
                TemplateItem.zone_id == item.zone_id,
                TemplateItem.name_key == key,
                TemplateItem.id != item.id,
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название пункта: такой пункт уже есть в зоне")
    item.name = cleaned
    item.name_key = key
    item.updated_at = now_utc()
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def delete_item(db: AsyncSession, item_id: int, expected_version: int) -> dict:
    item = await _get_item(db, item_id)
    zone = await _get_zone(db, item.zone_id)
    template = await _lock_template(db, zone.template_id, expected_version)
    await db.delete(item)
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def reorder_items(
    db: AsyncSession, zone_id: int, ids: list[int], expected_version: int
) -> dict:
    zone = await _get_zone(db, zone_id)
    template = await _lock_template(db, zone.template_id, expected_version)
    items = (
        await db.execute(select(TemplateItem).where(TemplateItem.zone_id == zone_id))
    ).scalars().all()
    current = {i.id for i in items}
    if len(ids) != len(set(ids)) or set(ids) != current:
        raise ApiError(422, "Порядок пунктов не совпадает с текущим шаблоном.")
    by_id = {i.id: i for i in items}
    for position, item_id in enumerate(ids):
        by_id[item_id].position = position
    _bump(template)
    await db.commit()
    return await get_template(db, template.id)


async def has_any_item(db: AsyncSession, template_id: int | None = None) -> bool:
    template = await _get_template_row(db, template_id)
    count = (
        await db.execute(
            select(func.count())
            .select_from(TemplateItem)
            .join(TemplateZone, TemplateZone.id == TemplateItem.zone_id)
            .where(TemplateZone.template_id == template.id)
        )
    ).scalar_one()
    return int(count) > 0
