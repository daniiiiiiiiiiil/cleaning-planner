from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import MSG_CONFLICT
from app.core.errors import ApiError
from app.core.timeutils import now_utc
from app.core.validation import name_key, require_length
from app.models import TemplateItem, TemplateState, TemplateZone


async def ensure_template_state(db: AsyncSession) -> TemplateState:
    state = await db.get(TemplateState, 1)
    if state is None:
        state = TemplateState(id=1, version=1)
        db.add(state)
        await db.flush()
    return state


async def get_template(db: AsyncSession) -> dict:
    state = await ensure_template_state(db)
    zones = (await db.execute(select(TemplateZone).order_by(TemplateZone.position, TemplateZone.id))).scalars().all()
    items = (
        await db.execute(select(TemplateItem).order_by(TemplateItem.zone_id, TemplateItem.position, TemplateItem.id))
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
    return {"version": state.version, "zones": zone_list, "total_items": total_items, "is_empty": total_items == 0}


async def _locked_state(db: AsyncSession, expected_version: int) -> TemplateState:
    state = (
        await db.execute(select(TemplateState).where(TemplateState.id == 1).with_for_update())
    ).scalar_one_or_none()
    if state is None:
        state = TemplateState(id=1, version=1)
        db.add(state)
        await db.flush()
    if state.version != expected_version:
        raise ApiError(409, MSG_CONFLICT)
    return state


def _bump(state: TemplateState) -> None:
    state.version += 1
    state.updated_at = now_utc()


async def add_zone(db: AsyncSession, name: str, expected_version: int) -> dict:
    state = await _locked_state(db, expected_version)
    cleaned = require_length(name, "Название зоны", 2, 50)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(select(TemplateZone).where(TemplateZone.name_key == key))
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название зоны: такая зона уже есть в шаблоне")
    max_pos = (await db.execute(select(func.coalesce(func.max(TemplateZone.position), -1)))).scalar_one()
    db.add(TemplateZone(name=cleaned, name_key=key, position=int(max_pos) + 1))
    _bump(state)
    await db.commit()
    return await get_template(db)


async def rename_zone(db: AsyncSession, zone_id: int, name: str, expected_version: int) -> dict:
    state = await _locked_state(db, expected_version)
    zone = await db.get(TemplateZone, zone_id)
    if zone is None:
        raise ApiError(404, "Зона не найдена.")
    cleaned = require_length(name, "Название зоны", 2, 50)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(
            select(TemplateZone).where(TemplateZone.name_key == key, TemplateZone.id != zone.id)
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название зоны: такая зона уже есть в шаблоне")
    zone.name = cleaned
    zone.name_key = key
    zone.updated_at = now_utc()
    _bump(state)
    await db.commit()
    return await get_template(db)


async def delete_zone(db: AsyncSession, zone_id: int, expected_version: int) -> dict:
    state = await _locked_state(db, expected_version)
    zone = await db.get(TemplateZone, zone_id)
    if zone is None:
        raise ApiError(404, "Зона не найдена.")
    await db.delete(zone)
    _bump(state)
    await db.commit()
    return await get_template(db)


async def reorder_zones(db: AsyncSession, ids: list[int], expected_version: int) -> dict:
    state = await _locked_state(db, expected_version)
    zones = (await db.execute(select(TemplateZone))).scalars().all()
    current = {z.id for z in zones}
    if len(ids) != len(set(ids)) or set(ids) != current:
        raise ApiError(422, "Порядок зон не совпадает с текущим шаблоном.")
    by_id = {z.id: z for z in zones}
    for position, zone_id in enumerate(ids):
        by_id[zone_id].position = position
    _bump(state)
    await db.commit()
    return await get_template(db)


async def add_item(db: AsyncSession, zone_id: int, name: str, expected_version: int) -> dict:
    state = await _locked_state(db, expected_version)
    zone = await db.get(TemplateZone, zone_id)
    if zone is None:
        raise ApiError(404, "Зона не найдена.")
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
            select(func.coalesce(func.max(TemplateItem.position), -1)).where(TemplateItem.zone_id == zone_id)
        )
    ).scalar_one()
    db.add(TemplateItem(zone_id=zone_id, name=cleaned, name_key=key, position=int(max_pos) + 1))
    _bump(state)
    await db.commit()
    return await get_template(db)


async def rename_item(db: AsyncSession, item_id: int, name: str, expected_version: int) -> dict:
    state = await _locked_state(db, expected_version)
    item = await db.get(TemplateItem, item_id)
    if item is None:
        raise ApiError(404, "Пункт не найден.")
    cleaned = require_length(name, "Название пункта", 2, 100)
    key = name_key(cleaned)
    duplicate = (
        await db.execute(
            select(TemplateItem).where(
                TemplateItem.zone_id == item.zone_id, TemplateItem.name_key == key, TemplateItem.id != item.id
            )
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        raise ApiError(422, "Название пункта: такой пункт уже есть в зоне")
    item.name = cleaned
    item.name_key = key
    item.updated_at = now_utc()
    _bump(state)
    await db.commit()
    return await get_template(db)


async def delete_item(db: AsyncSession, item_id: int, expected_version: int) -> dict:
    state = await _locked_state(db, expected_version)
    item = await db.get(TemplateItem, item_id)
    if item is None:
        raise ApiError(404, "Пункт не найден.")
    await db.delete(item)
    _bump(state)
    await db.commit()
    return await get_template(db)


async def reorder_items(db: AsyncSession, zone_id: int, ids: list[int], expected_version: int) -> dict:
    state = await _locked_state(db, expected_version)
    zone = await db.get(TemplateZone, zone_id)
    if zone is None:
        raise ApiError(404, "Зона не найдена.")
    items = (
        await db.execute(select(TemplateItem).where(TemplateItem.zone_id == zone_id))
    ).scalars().all()
    current = {i.id for i in items}
    if len(ids) != len(set(ids)) or set(ids) != current:
        raise ApiError(422, "Порядок пунктов не совпадает с текущим шаблоном.")
    by_id = {i.id: i for i in items}
    for position, item_id in enumerate(ids):
        by_id[item_id].position = position
    _bump(state)
    await db.commit()
    return await get_template(db)


async def has_any_item(db: AsyncSession) -> bool:
    count = (await db.execute(select(func.count()).select_from(TemplateItem))).scalar_one()
    return int(count) > 0
