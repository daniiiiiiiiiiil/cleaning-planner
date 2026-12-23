"""multi templates, schedule fields, repeat series, per-template reminders

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-23

Existing data is preserved: old template becomes «Основной», cleanings point to it
and receive default start time 09:00 / place «Офис», old reminder row points to it.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()

    # --- Приглашения: роль, которую нужно выдать при регистрации ---
    op.add_column("staff_invitations", sa.Column("role_code", sa.String(32), nullable=True))

    # --- Несколько шаблонов. Старый singleton-шаблон становится «Основной» ---
    op.rename_table("template_state", "cleaning_templates")
    op.add_column("cleaning_templates", sa.Column("name", sa.String(50), nullable=True))
    op.add_column("cleaning_templates", sa.Column("name_key", sa.String(50), nullable=True))
    op.add_column("cleaning_templates", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    bind.execute(
        sa.text(
            "UPDATE cleaning_templates SET name = 'Основной', name_key = 'основной', "
            "created_at = COALESCE(updated_at, now()) WHERE name IS NULL"
        )
    )
    default_id = bind.execute(
        sa.text("SELECT id FROM cleaning_templates ORDER BY id LIMIT 1")
    ).scalar_one_or_none()
    if default_id is None:
        default_id = bind.execute(
            sa.text(
                "INSERT INTO cleaning_templates (name, name_key, version, created_at, updated_at) "
                "VALUES ('Основной', 'основной', 1, now(), now()) RETURNING id"
            )
        ).scalar_one()
    op.alter_column("cleaning_templates", "name", nullable=False)
    op.alter_column("cleaning_templates", "name_key", nullable=False)
    op.alter_column("cleaning_templates", "created_at", nullable=False)
    op.create_unique_constraint(
        "uq_cleaning_templates_name_key", "cleaning_templates", ["name_key"]
    )
    # Старый singleton вставлялся с явным id=1, поэтому serial-последовательность
    # после переименования нужно догнать до max(id)+1 — иначе следующий шаблон
    # получит id=1 и упадёт на первичном ключе.
    bind.execute(
        sa.text(
            "SELECT setval(pg_get_serial_sequence('cleaning_templates', 'id'), "
            "COALESCE((SELECT MAX(id) FROM cleaning_templates), 0) + 1, false)"
        )
    )

    op.add_column("template_zones", sa.Column("template_id", sa.Integer(), nullable=True))
    bind.execute(
        sa.text("UPDATE template_zones SET template_id = :tid WHERE template_id IS NULL"),
        {"tid": int(default_id)},
    )
    op.alter_column("template_zones", "template_id", nullable=False)
    op.create_foreign_key(
        "fk_template_zones_template_id_cleaning_templates",
        "template_zones",
        "cleaning_templates",
        ["template_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_template_zones_template_id", "template_zones", ["template_id"])
    op.drop_constraint("uq_template_zones_name_key", "template_zones", type_="unique")
    op.create_unique_constraint(
        "uq_template_zones_template_name_key", "template_zones", ["template_id", "name_key"]
    )

    # --- Уборка: шаблон, время начала, место; несколько уборок на дату ---
    op.add_column("cleanings", sa.Column("template_id", sa.Integer(), nullable=True))
    op.add_column("cleanings", sa.Column("start_time", sa.Time(), nullable=True))
    op.add_column("cleanings", sa.Column("place", sa.String(200), nullable=True))
    bind.execute(
        sa.text(
            "UPDATE cleanings SET template_id = COALESCE(template_id, :tid), "
            "start_time = COALESCE(start_time, '09:00'::time), "
            "place = COALESCE(NULLIF(place, ''), 'Офис')"
        ),
        {"tid": int(default_id)},
    )
    op.alter_column("cleanings", "template_id", nullable=False)
    op.alter_column("cleanings", "start_time", nullable=False)
    op.alter_column("cleanings", "place", nullable=False)
    op.create_foreign_key(
        "fk_cleanings_template_id_cleaning_templates",
        "cleanings",
        "cleaning_templates",
        ["template_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_cleanings_template_id", "cleanings", ["template_id"])
    op.drop_index(
        "uq_cleanings_active_date",
        table_name="cleanings",
        postgresql_where=sa.text("status <> 'cancelled'"),
    )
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

    # --- Независимые серии повторов ---
    op.create_table(
        "cleaning_repeats",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("executor_id", sa.Integer(), nullable=True),
        sa.Column("template_id", sa.Integer(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("place", sa.String(200), nullable=False),
        sa.Column("weekdays", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column("created_count", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "total_count >= 1 AND total_count <= 100",
            name=op.f("ck_cleaning_repeats_total_count_range"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"],
            name=op.f("fk_cleaning_repeats_created_by_user_id_users"), ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["executor_id"], ["executors.id"],
            name=op.f("fk_cleaning_repeats_executor_id_executors"), ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"], ["cleaning_templates.id"],
            name=op.f("fk_cleaning_repeats_template_id_cleaning_templates"), ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cleaning_repeats")),
    )
    op.create_index("ix_cleaning_repeats_executor_id", "cleaning_repeats", ["executor_id"])
    op.create_index("ix_cleaning_repeats_template_id", "cleaning_repeats", ["template_id"])
    op.add_column("cleanings", sa.Column("repeat_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_cleanings_repeat_id_cleaning_repeats",
        "cleanings",
        "cleaning_repeats",
        ["repeat_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_cleanings_repeat_id", "cleanings", ["repeat_id"])

    # Старый единственный повтор переносим в серию, не теряя уже созданные уборки.
    old_settings = bind.execute(
        sa.text(
            "SELECT repeat_active, repeat_weekdays, default_executor_id "
            "FROM schedule_settings WHERE id = 1"
        )
    ).mappings().first()
    managed_rows = bind.execute(
        sa.text(
            "SELECT id, executor_id, date, created_at FROM cleanings "
            "WHERE origin = 'repeat' AND repeat_managed = true ORDER BY id"
        )
    ).mappings().all()
    if old_settings and (old_settings["repeat_active"] or managed_rows):
        weekdays = list(old_settings["repeat_weekdays"] or [])
        active_managed = [r for r in managed_rows if r["executor_id"] is not None]
        executor_id = old_settings["default_executor_id"]
        if executor_id is None and active_managed:
            executor_id = active_managed[-1]["executor_id"]
        count = min(100, max(1, len(managed_rows)))
        active = bool(old_settings["repeat_active"] and weekdays)
        now_row = bind.execute(sa.text("SELECT now()")).scalar_one()
        legacy_id = bind.execute(
            sa.text(
                "INSERT INTO cleaning_repeats "
                "(executor_id, template_id, start_time, place, weekdays, total_count, "
                " created_count, is_active, created_at, updated_at, version) "
                "VALUES (:executor_id, :template_id, '09:00'::time, 'Офис', "
                " CAST(:weekdays AS jsonb), :total_count, :created_count, :active, :now, :now, 1) "
                "RETURNING id"
            ),
            {
                "executor_id": executor_id,
                "template_id": int(default_id),
                "weekdays": __import__("json").dumps(weekdays),
                "total_count": count,
                "created_count": min(100, len(managed_rows)),
                "active": active,
                "now": now_row,
            },
        ).scalar_one()
        if managed_rows:
            bind.execute(
                sa.text(
                    "UPDATE cleanings SET repeat_id = :rid "
                    "WHERE origin = 'repeat' AND repeat_managed = true"
                ),
                {"rid": int(legacy_id)},
            )

    # --- Напоминания: настройки на каждый шаблон + выбранные получатели ---
    op.add_column("reminder_settings", sa.Column("template_id", sa.Integer(), nullable=True))
    op.add_column(
        "reminder_settings",
        sa.Column("recipients_all", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    bind.execute(
        sa.text("UPDATE reminder_settings SET template_id = :tid WHERE template_id IS NULL"),
        {"tid": int(default_id)},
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
        "ix_reminder_settings_template_id", "reminder_settings", ["template_id"], unique=True
    )
    # Та же история: у старой singleton-строки id=1 был задан вручную.
    bind.execute(
        sa.text(
            "SELECT setval(pg_get_serial_sequence('reminder_settings', 'id'), "
            "COALESCE((SELECT MAX(id) FROM reminder_settings), 0) + 1, false)"
        )
    )
    op.create_table(
        "reminder_recipients",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("reminder_settings_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["reminder_settings_id"], ["reminder_settings.id"],
            name=op.f("fk_reminder_recipients_reminder_settings_id_reminder_settings"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"],
            name=op.f("fk_reminder_recipients_user_id_users"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reminder_recipients")),
        sa.UniqueConstraint(
            "reminder_settings_id", "user_id",
            name="uq_reminder_recipients_settings_user",
        ),
    )
    op.create_index(
        "ix_reminder_recipients_reminder_settings_id", "reminder_recipients", ["reminder_settings_id"]
    )
    op.create_index("ix_reminder_recipients_user_id", "reminder_recipients", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_reminder_recipients_user_id", table_name="reminder_recipients")
    op.drop_index(
        "ix_reminder_recipients_reminder_settings_id", table_name="reminder_recipients"
    )
    op.drop_table("reminder_recipients")
    op.drop_index("ix_reminder_settings_template_id", table_name="reminder_settings")
    op.drop_constraint(
        "fk_reminder_settings_template_id_cleaning_templates",
        "reminder_settings",
        type_="foreignkey",
    )
    op.drop_column("reminder_settings", "template_id")
    op.drop_column("reminder_settings", "recipients_all")

    op.drop_index("ix_cleanings_repeat_id", table_name="cleanings")
    op.drop_constraint("fk_cleanings_repeat_id_cleaning_repeats", "cleanings", type_="foreignkey")
    op.drop_column("cleanings", "repeat_id")
    op.drop_index("ix_cleaning_repeats_template_id", table_name="cleaning_repeats")
    op.drop_index("ix_cleaning_repeats_executor_id", table_name="cleaning_repeats")
    op.drop_table("cleaning_repeats")

    op.drop_index("uq_cleanings_slot_unassigned", table_name="cleanings")
    op.drop_index("uq_cleanings_slot_executor", table_name="cleanings")
    op.create_index(
        "uq_cleanings_active_date",
        "cleanings",
        ["date"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled'"),
    )
    op.drop_index("ix_cleanings_template_id", table_name="cleanings")
    op.drop_constraint("fk_cleanings_template_id_cleaning_templates", "cleanings", type_="foreignkey")
    op.drop_column("cleanings", "place")
    op.drop_column("cleanings", "start_time")
    op.drop_column("cleanings", "template_id")

    op.drop_constraint("uq_template_zones_template_name_key", "template_zones", type_="unique")
    op.create_unique_constraint("uq_template_zones_name_key", "template_zones", ["name_key"])
    op.drop_index("ix_template_zones_template_id", table_name="template_zones")
    op.drop_constraint("fk_template_zones_template_id_cleaning_templates", "template_zones", type_="foreignkey")
    op.drop_column("template_zones", "template_id")

    op.drop_constraint("uq_cleaning_templates_name_key", "cleaning_templates", type_="unique")
    op.drop_column("cleaning_templates", "created_at")
    op.drop_column("cleaning_templates", "name_key")
    op.drop_column("cleaning_templates", "name")
    op.rename_table("cleaning_templates", "template_state")
    op.drop_column("staff_invitations", "role_code")
