from __future__ import annotations

import hashlib
import hmac
import secrets

from app.config import settings


def new_token(nbytes: int = 32) -> str:
    """Криптографически случайный токен (в БД попадает только его хэш)."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def token_digest(raw: str) -> str:
    return hash_token(raw)


def verify_hmac(secret: str, message: str, expected_hex: str) -> bool:
    try:
        computed = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    except Exception:
        return False
    return hmac.compare_digest(computed.lower(), (expected_hex or "").lower())


def public_url(path: str) -> str:
    return settings.public_base_url.rstrip("/") + "/" + path.lstrip("/")


def telegram_bot_link(payload: str) -> str:
    username = settings.telegram_bot_username.strip().lstrip("@")
    if not username:
        return ""
    return f"https://t.me/{username}?start={payload}"


def executor_link(token: str) -> str:
    return public_url(f"e/{token}")


def invite_link(token: str) -> str:
    return public_url(f"invite/{token}")
