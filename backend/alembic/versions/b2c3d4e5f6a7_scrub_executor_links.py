"""scrub executor links from notification texts

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-23
"""
from __future__ import annotations

import re

from alembic import op
import sqlalchemy as sa

revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None

_LINK_RE = re.compile(r"https?://[^\s]*?/(?:e|executor-link)/[A-Za-z0-9_-]+")
_PLACEHOLDER = "{{executor_link}}"


def upgrade() -> None:
    # Старые версии клали готовый URL с сырым токеном в notifications.text.
    # Заменяем его плейсхолдером: при отправке/повторе ссылка выпускается заново,
    # а в executor_access_links по-прежнему хранится только SHA-256 токена.
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, text FROM notifications "
            "WHERE text LIKE '%/e/%' OR text LIKE '%/executor-link/%'"
        )
    ).fetchall()
    for notification_id, text in rows:
        scrubbed = _LINK_RE.sub(_PLACEHOLDER, text or "")
        if scrubbed != text:
            bind.execute(
                sa.text("UPDATE notifications SET text = :text WHERE id = :id"),
                {"text": scrubbed, "id": notification_id},
            )


def downgrade() -> None:
    # Токен нельзя восстановить из хеша (и не нужно: открытый токен в БД запрещён).
    pass
