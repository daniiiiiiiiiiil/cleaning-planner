"""bot-first staff invitations; remove the procurement role

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Роль «Ответственный за закупки» больше не существует. Удаляем только
    # назначения этой роли; сами пользователи и другие их роли остаются.
    op.execute(
        sa.text("DELETE FROM user_roles WHERE role = 'procurement_responsible'")
    )
    op.add_column(
        "staff_invitations",
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "staff_invitations",
        sa.Column("telegram_chat_id", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "staff_invitations",
        sa.Column("telegram_username", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "staff_invitations",
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_staff_invitations_telegram_user_id",
        "staff_invitations",
        ["telegram_user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_staff_invitations_telegram_user_id", table_name="staff_invitations"
    )
    op.drop_column("staff_invitations", "started_at")
    op.drop_column("staff_invitations", "telegram_username")
    op.drop_column("staff_invitations", "telegram_chat_id")
    op.drop_column("staff_invitations", "telegram_user_id")
    # Удалённые назначения роли не восстанавливаем: их нельзя отличить от
    # намеренно снятых, а сама роль исключена из системы.
