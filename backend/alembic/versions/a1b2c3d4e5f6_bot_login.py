"""bot login requests

Revision ID: a1b2c3d4e5f6
Revises: 5d9f4eb03323
"""
from alembic import op
import sqlalchemy as sa

revision = "a1b2c3d4e5f6"
down_revision = "5d9f4eb03323"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bot_login_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("secret_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
        sa.Column("telegram_username", sa.String(64), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_bot_login_requests"),
        sa.UniqueConstraint("code_hash", name="uq_bot_login_requests_code_hash"),
        sa.UniqueConstraint("secret_hash", name="uq_bot_login_requests_secret_hash"),
    )


def downgrade() -> None:
    op.drop_table("bot_login_requests")
