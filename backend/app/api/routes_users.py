from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    AuthContext,
    require_any_special,
    require_people_access,
    require_system_admin,
)
from app.api.schemas import ChangeNameIn, EnabledIn, FirstHolderIn, RoleToggleIn, StaffInviteIn
from app.core.constants import ROLE_LABELS, SPECIAL_ROLES
from app.core.timeutils import now_utc
from app.db import get_db
from app.models import (
    Cleaning,
    Executor,
    Notification,
    ServiceHeartbeat,
    User,
    UserRole,
)
from app.services.users import (
    assign_first_role_system,
    create_staff_invitation,
    get_roles,
    list_users,
    rename_user,
    serialize_user,
    set_special_role,
    set_user_enabled,
)

router = APIRouter(prefix="/api", tags=["users"])


@router.get("/users")
async def users_list(
    ctx: AuthContext = Depends(require_people_access), db: AsyncSession = Depends(get_db)
):
    users = await list_users(db)
    counts_rows = (
        await db.execute(
            select(UserRole.role, func.count(UserRole.id))
            .join(User, User.id == UserRole.user_id)
            .where(User.is_enabled.is_(True))
            .group_by(UserRole.role)
        )
    ).all()
    counts = {role: int(count) for role, count in counts_rows}
    roles = []
    for code in SPECIAL_ROLES:
        holders = counts.get(code, 0)
        roles.append(
            {
                "code": code,
                "label": ROLE_LABELS[code],
                "holders_count": holders,
                "has_holder": holders > 0,
                "can_toggle": code in ctx.roles,
                "can_assign_first": bool(ctx.user.is_system_admin and holders == 0),
            }
        )
    return {"users": users, "roles": roles, "viewer_can_manage": ctx.has_any_special}


@router.post("/users/invitations")
async def invite_user(
    payload: StaffInviteIn | None = None,
    invite_type: str | None = Query(default=None),
    invite_kind: str | None = Query(default=None, alias="type"),
    ctx: AuthContext = Depends(require_any_special),
    db: AsyncSession = Depends(get_db),
):
    kind = payload.invite_type if payload is not None else (invite_type or invite_kind or "employee")
    result = await create_staff_invitation(db, ctx.user, invite_type=kind)
    return result


@router.patch("/users/{user_id}/name")
async def user_rename(
    user_id: int,
    payload: ChangeNameIn,
    ctx: AuthContext = Depends(require_people_access),
    db: AsyncSession = Depends(get_db),
):
    # Сервис сам проверяет: своё имя можно менять всегда, чужое — только с особой ролью.
    return await rename_user(db, ctx.user, user_id, payload.full_name, payload.version)


@router.patch("/users/{user_id}/enabled")
async def user_enabled(
    user_id: int,
    payload: EnabledIn,
    ctx: AuthContext = Depends(require_any_special),
    db: AsyncSession = Depends(get_db),
):
    return await set_user_enabled(db, ctx.user, user_id, payload.enabled, payload.version)


@router.patch("/users/{user_id}/roles/{role}")
async def user_role(
    user_id: int,
    role: str,
    payload: RoleToggleIn,
    ctx: AuthContext = Depends(require_any_special),
    db: AsyncSession = Depends(get_db),
):
    return await set_special_role(
        db, ctx.user, user_id, role, payload.enabled, payload.version
    )


@router.post("/system/roles/{role}/first-holder")
async def system_first_holder(
    role: str,
    payload: FirstHolderIn,
    ctx: AuthContext = Depends(require_system_admin),
    db: AsyncSession = Depends(get_db),
):
    return await assign_first_role_system(
        db, ctx.user, payload.user_id, role, payload.version
    )


@router.get("/system/status")
async def system_status(
    ctx: AuthContext = Depends(require_system_admin), db: AsyncSession = Depends(get_db)
):
    users_total = int((await db.execute(select(func.count()).select_from(User))).scalar_one())
    users_enabled = int(
        (
            await db.execute(select(func.count()).select_from(User).where(User.is_enabled.is_(True)))
        ).scalar_one()
    )
    executors_total = int((await db.execute(select(func.count()).select_from(Executor))).scalar_one())
    executors_active = int(
        (
            await db.execute(
                select(func.count()).select_from(Executor).where(Executor.is_revoked.is_(False))
            )
        ).scalar_one()
    )
    status_rows = (
        await db.execute(select(Cleaning.status, func.count(Cleaning.id)).group_by(Cleaning.status))
    ).all()
    notifications_rows = (
        await db.execute(
            select(Notification.status, func.count(Notification.id)).group_by(Notification.status)
        )
    ).all()
    unsynced_calendar = int(
        (
            await db.execute(
                select(func.count()).select_from(Cleaning).where(Cleaning.calendar_state == "unsynced")
            )
        ).scalar_one()
    )
    heartbeats = (await db.execute(select(ServiceHeartbeat))).scalars().all()
    return {
        "server_time": now_utc().isoformat(),
        "users_total": users_total,
        "users_enabled": users_enabled,
        "executors_total": executors_total,
        "executors_active": executors_active,
        "cleanings": {status: int(count) for status, count in status_rows},
        "notifications": {status: int(count) for status, count in notifications_rows},
        "calendar_unsynced": unsynced_calendar,
        "services": [
            {
                "name": hb.name,
                "last_seen_at": hb.last_seen_at.isoformat() if hb.last_seen_at else None,
                "details": hb.details,
            }
            for hb in sorted(heartbeats, key=lambda h: h.name)
        ],
    }
