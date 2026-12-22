"""telegram login requests (deep-link вход)

Revision ID: 9f2c4b7a1d10
Revises: 5d9f4eb03323
Create Date: 2026-12-22 23:10:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9f2c4b7a1d10"
down_revision: Union[str, None] = "5d9f4eb03323"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "pending_registrations",
        sa.Column("telegram_chat_id", sa.BigInteger(), nullable=True),
    )
    op.create_table(
        "telegram_login_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("invitation_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
        sa.Column("telegram_chat_id", sa.BigInteger(), nullable=True),
        sa.Column("telegram_username", sa.String(length=64), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("ip", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(
            ["invitation_id"],
            ["staff_invitations.id"],
            name=op.f("fk_telegram_login_requests_invitation_id_staff_invitations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_telegram_login_requests_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_login_requests")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_telegram_login_requests_token_hash")),
    )
    op.create_index(
        op.f("ix_telegram_login_requests_invitation_id"),
        "telegram_login_requests",
        ["invitation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_telegram_login_requests_status"),
        "telegram_login_requests",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_telegram_login_requests_expires_at"),
        "telegram_login_requests",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_telegram_login_requests_telegram_user_id"),
        "telegram_login_requests",
        ["telegram_user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_telegram_login_requests_telegram_user_id"),
        table_name="telegram_login_requests",
    )
    op.drop_index(
        op.f("ix_telegram_login_requests_expires_at"),
        table_name="telegram_login_requests",
    )
    op.drop_index(
        op.f("ix_telegram_login_requests_status"), table_name="telegram_login_requests"
    )
    op.drop_index(
        op.f("ix_telegram_login_requests_invitation_id"),
        table_name="telegram_login_requests",
    )
    op.drop_table("telegram_login_requests")
    op.drop_column("pending_registrations", "telegram_chat_id")
