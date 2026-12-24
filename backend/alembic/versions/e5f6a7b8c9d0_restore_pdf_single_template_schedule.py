"""Вернуть единый шаблон, одну уборку на дату, один повтор и общие напоминания по PDF.

Данные не удаляются: несколько шаблонов сливаются в один, дубли активных уборок
на одну дату снимаются как скрытые отменённые, старые серии повторов остаются
архивом (is_active=false), а из их настроек восстанавливается один общий повтор.

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-24
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import sqlalchemy as sa
from alembic import op


revision = "e5f6a7b8c9d0"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None


def _merge_templates(conn) -> int | None:
    canonical = conn.execute(
        sa.text("SELECT COALESCE(MIN(id), 0) FROM cleaning_templates")
    ).scalar_one()
    if not canonical:
        return None
    canonical_zones = {
        row.name_key: row.id
        for row in conn.execute(
            sa.text(
                "SELECT id, name_key FROM template_zones WHERE template_id = :c"
            ),
            {"c": canonical},
        )
    }
    next_zone_pos = int(
        conn.execute(
            sa.text(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM template_zones "
                "WHERE template_id = :c"
            ),
            {"c": canonical},
        ).scalar_one()
    )
    zones = conn.execute(
        sa.text(
            "SELECT id, name_key FROM template_zones "
            "WHERE template_id <> :c ORDER BY template_id, position, id"
        ),
        {"c": canonical},
    ).all()
    for zone in zones:
        target_id = canonical_zones.get(zone.name_key)
        if target_id is None:
            conn.execute(
                sa.text(
                    "UPDATE template_zones SET template_id = :c, position = :pos "
                    "WHERE id = :id"
                ),
                {"c": canonical, "pos": next_zone_pos, "id": zone.id},
            )
            canonical_zones[zone.name_key] = zone.id
            next_zone_pos += 1
            continue

        # Одинаковая зона: переносим только отсутствующие по имени пункты,
        # дубликат определения шаблона удаляем (исторические снимки не тронуты).
        next_item_pos = int(
            conn.execute(
                sa.text(
                    "SELECT COALESCE(MAX(position), -1) + 1 FROM template_items "
                    "WHERE zone_id = :z"
                ),
                {"z": target_id},
            ).scalar_one()
        )
        source_items = conn.execute(
            sa.text(
                "SELECT id, name_key FROM template_items WHERE zone_id = :z "
                "ORDER BY position, id"
            ),
            {"z": zone.id},
        ).all()
        for item in source_items:
            duplicate = conn.execute(
                sa.text(
                    "SELECT id FROM template_items "
                    "WHERE zone_id = :z AND name_key = :key"
                ),
                {"z": target_id, "key": item.name_key},
            ).scalar_one_or_none()
            if duplicate is None:
                conn.execute(
                    sa.text(
                        "UPDATE template_items SET zone_id = :target, position = :pos "
                        "WHERE id = :id"
                    ),
                    {"target": target_id, "pos": next_item_pos, "id": item.id},
                )
                next_item_pos += 1
            else:
                conn.execute(
                    sa.text("DELETE FROM template_items WHERE id = :id"),
                    {"id": item.id},
                )
        conn.execute(sa.text("DELETE FROM template_zones WHERE id = :id"), {"id": zone.id})

    conn.execute(
        sa.text("UPDATE cleanings SET template_id = :c WHERE template_id <> :c"),
        {"c": canonical},
    )
    conn.execute(
        sa.text("UPDATE cleaning_repeats SET template_id = :c WHERE template_id <> :c"),
        {"c": canonical},
    )
    return int(canonical)


def _collapse_reminders(conn, canonical: int | None) -> None:
    chosen = conn.execute(
        sa.text(
            "SELECT id FROM reminder_settings ORDER BY "
            "(id = 1) DESC, (template_id = :c) DESC, id LIMIT 1"
        ),
        {"c": canonical},
    ).scalar_one_or_none()
    if chosen is not None:
        # Все выборки получателей отменяются: по ТЗ напоминание получают все
        # активные сотрудники с подключённым ботом.
        conn.execute(sa.text("DELETE FROM reminder_recipients"))
        conn.execute(
            sa.text("DELETE FROM reminder_settings WHERE id <> :id"),
            {"id": chosen},
        )
        if chosen != 1:
            conn.execute(
                sa.text("UPDATE reminder_settings SET id = 1 WHERE id = :id"),
                {"id": chosen},
            )
        if canonical is not None:
            conn.execute(
                sa.text(
                    "UPDATE reminder_settings SET template_id = :c, recipients_all = true "
                    "WHERE id = 1"
                ),
                {"c": canonical},
            )
        else:
            conn.execute(
                sa.text("UPDATE reminder_settings SET recipients_all = true WHERE id = 1")
            )


def _choose_global_repeat(conn, today: date) -> None:
    rows = conn.execute(
        sa.text(
            "SELECT id, executor_id, weekdays, is_active FROM cleaning_repeats "
            "ORDER BY id"
        )
    ).all()
    if not rows:
        return
    active_rows = [row for row in rows if row.is_active]
    source_rows = active_rows or rows
    weekdays: set[int] = set()
    for row in source_rows:
        for value in row.weekdays or []:
            try:
                if 0 <= int(value) <= 6:
                    weekdays.add(int(value))
            except (TypeError, ValueError):
                continue
    latest = source_rows[-1]
    conn.execute(
        sa.text(
            "UPDATE schedule_settings SET repeat_active = :active, "
            "repeat_weekdays = CAST(:days AS jsonb), default_executor_id = :executor, "
            "last_topup_date = :topup"
        ),
        {
            "active": bool(active_rows),
            "days": json.dumps(sorted(weekdays)),
            "executor": latest.executor_id,
            # Активному повтору даём добрать горизонт 56 дней на ближайшем тике
            # 00:05; фоновый проход сам пропустит занятые даты.
            "topup": today - timedelta(days=56) if active_rows else None,
        },
    )
    active_ids = [row.id for row in active_rows]
    # Серии больше не являются независимыми; таблица остаётся архивом.
    conn.execute(sa.text("UPDATE cleaning_repeats SET is_active = false"))

    # После остановки повтора по ТЗ запланированные repeat-managed уборки на
    # будущие даты снимаются. Для inactive-архива делаем то же при миграции.
    params: dict = {"today": today}
    if active_ids:
        params["active_ids"] = tuple(active_ids)
        condition = "repeat_id IS NULL OR repeat_id NOT IN :active_ids"
    else:
        condition = "repeat_id IS NOT NULL OR repeat_id IS NULL"
    ids = conn.execute(
        sa.text(
            f"SELECT id FROM cleanings WHERE date > :today AND status = 'planned' "
            f"AND origin = 'repeat' AND repeat_managed IS TRUE AND ({condition})"
        ),
        params,
    ).scalars().all()
    for cleaning_id in ids:
        conn.execute(
            sa.text(
                "UPDATE cleanings SET status = 'cancelled', hidden_from_schedule = true, "
                "cancelled_at = now(), reminder_due_at = NULL, executor_task_due_at = NULL, "
                "version = version + 1 WHERE id = :id"
            ),
            {"id": cleaning_id},
        )
    if ids:
        conn.execute(
            sa.text(
                "UPDATE notifications SET status = 'cancelled', last_error = 'Событие отменено' "
                "WHERE cleaning_id = ANY(:ids) AND status = 'pending'"
            ),
            {"ids": list(ids)},
        )


def _deduplicate_scheduled_dates(conn) -> None:
    rows = conn.execute(
        sa.text(
            "SELECT id, date FROM cleanings WHERE status IN ('planned', 'in_progress') "
            "ORDER BY date, CASE WHEN status = 'in_progress' THEN 0 ELSE 1 END, id"
        )
    ).all()
    seen: set[date] = set()
    for row in rows:
        if row.date not in seen:
            seen.add(row.date)
            continue
        conn.execute(
            sa.text(
                "UPDATE cleanings SET status = 'cancelled', hidden_from_schedule = true, "
                "cancelled_at = now(), reminder_due_at = NULL, executor_task_due_at = NULL, "
                "version = version + 1 WHERE id = :id"
            ),
            {"id": row.id},
        )
        conn.execute(
            sa.text(
                "UPDATE notifications SET status = 'cancelled', last_error = 'Событие отменено' "
                "WHERE cleaning_id = :id AND status = 'pending'"
            ),
            {"id": row.id},
        )


def upgrade() -> None:
    conn = op.get_bind()
    canonical = _merge_templates(conn)
    _collapse_reminders(conn, canonical)

    # Один повтор: таблица CleaningRepeat остаётся архивом, а рабочими
    # становятся прежние singleton-поля ScheduleSettings.
    today = conn.execute(sa.text("SELECT CURRENT_DATE")).scalar_one()
    _choose_global_repeat(conn, today)
    _deduplicate_scheduled_dates(conn)

    # Лишние шаблоны уже слиты и все ссылки переведены на канонический.
    if canonical is not None:
        conn.execute(
            sa.text("DELETE FROM cleaning_templates WHERE id <> :c"), {"c": canonical}
        )

    # Убираем возможность нескольких шаблонов/настроек на уровне БД.
    op.drop_constraint("uq_template_zones_template_name_key", "template_zones", type_="unique")
    op.create_unique_constraint("uq_template_zones_name_key", "template_zones", ["name_key"])
    if canonical is not None:
        op.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_cleaning_templates_singleton "
            "ON cleaning_templates ((true))"
        )
    # В старой схеме уже был один singleton-id=1; он остаётся выбранным.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_reminder_settings_singleton "
        "ON reminder_settings ((true))"
    )
    # Напоминание — снова одна общая настройка текста/времени.
    op.drop_table("reminder_recipients")
    op.drop_column("reminder_settings", "recipients_all")
    op.drop_column("reminder_settings", "template_id")

    # Одна уборка на дату. Исторические дубли completed/not_done (данные старой
    # версии) сохраняем как есть; уникальность гарантируем для всех создаваемых
    # и переносимых planned/in_progress. Сервис дополнительно проверяет любую
    # дату со статусом != cancelled, включая историческую.
    op.drop_index("uq_cleanings_slot_unassigned", table_name="cleanings")
    op.drop_index("uq_cleanings_slot_executor", table_name="cleanings")
    op.create_index(
        "uq_cleanings_active_date",
        "cleanings",
        ["date"],
        unique=True,
        postgresql_where=sa.text("status IN ('planned', 'in_progress')"),
    )


def downgrade() -> None:
    conn = op.get_bind()
    canonical = conn.execute(
        sa.text("SELECT COALESCE(MIN(id), 0) FROM cleaning_templates")
    ).scalar_one()
    op.drop_index("uq_cleanings_active_date", table_name="cleanings")
    op.create_index(
        "uq_cleanings_slot_executor",
        "cleanings",
        ["executor_id", "date", "start_time", "place"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled' AND executor_id IS NOT NULL"),
    )
    op.create_index(
        "uq_cleanings_slot_unassigned",
        "cleanings",
        ["date", "start_time", "place"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled' AND executor_id IS NULL"),
    )
    op.drop_index("uq_reminder_settings_singleton", table_name="reminder_settings")
    op.drop_index("uq_cleaning_templates_singleton", table_name="cleaning_templates")
    op.drop_constraint("uq_template_zones_name_key", "template_zones", type_="unique")
    op.create_unique_constraint(
        "uq_template_zones_template_name_key", "template_zones", ["template_id", "name_key"]
    )
    if canonical:
        op.add_column(
            "reminder_settings",
            sa.Column("template_id", sa.Integer(), nullable=True),
        )
        op.add_column(
            "reminder_settings",
            sa.Column(
                "recipients_all", sa.Boolean(), nullable=False, server_default=sa.true()
            ),
        )
        conn.execute(
            sa.text("UPDATE reminder_settings SET template_id = :c"), {"c": canonical}
        )
        op.alter_column("reminder_settings", "template_id", nullable=False)
        op.create_foreign_key(
            "fk_reminder_settings_template_id_cleaning_templates",
            "reminder_settings",
            "cleaning_templates",
            ["template_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(
            "ix_reminder_settings_template_id",
            "reminder_settings",
            ["template_id"],
            unique=True,
        )
        op.create_table(
            "reminder_recipients",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("reminder_settings_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.ForeignKeyConstraint(["reminder_settings_id"], ["reminder_settings.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "reminder_settings_id", "user_id", name="uq_reminder_recipients_settings_user"
            ),
        )
        op.create_index(
            "ix_reminder_recipients_reminder_settings_id",
            "reminder_recipients",
            ["reminder_settings_id"],
        )
        op.create_index(
            "ix_reminder_recipients_user_id", "reminder_recipients", ["user_id"]
        )
