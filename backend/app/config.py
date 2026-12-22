from __future__ import annotations

from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки берутся только из переменных окружения / .env (секреты не в коде)."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "development"
    database_url: str = "postgresql+psycopg://office:office@127.0.0.1:55432/office_dev"
    company_timezone: str = "Europe/Moscow"
    public_base_url: str = "https://localhost"

    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    telegram_auth_max_age_seconds: int = 300
    # Вход по одноразовой deep-link ссылке в бота (основной путь, не зависит от telegram.org).
    telegram_login_ttl_seconds: int = 600
    telegram_login_poll_interval_ms: int = 2000

    # Прокси для исходящих запросов к Telegram. Приоритет: TELEGRAM_PROXY, затем
    # HTTPS_PROXY, HTTP_PROXY, ALL_PROXY. Секреты в URL не логируются.
    telegram_proxy: str = ""
    https_proxy: str = ""
    http_proxy: str = ""
    all_proxy: str = ""
    telegram_health_timeout_seconds: float = 10.0
    google_health_timeout_seconds: float = 8.0

    initial_admin_telegram_id: int | None = None
    initial_admin_full_name: str = ""
    initial_admin_enabled: bool = True
    initial_admin_is_system_admin: bool = True
    initial_admin_grant_cleaning_responsible: bool = True

    session_ttl_days: int = 30
    session_cookie_name: str = "office_session"
    session_cookie_secure: bool = True

    google_calendar_id: str = ""
    google_service_account_file: str = ""

    log_dir: str = "logs"
    scheduler_tick_seconds: float = 10.0
    notification_max_attempts: int = 3
    notification_retry_seconds: int = 60
    calendar_retry_minutes: int = 10

    staff_invitation_ttl_days: int = 7
    executor_invitation_ttl_days: int = 7
    pending_registration_ttl_minutes: int = 60
    bot_connect_ttl_minutes: int = 30

    repeat_horizon_days: int = 56

    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 600
    rate_limit_auth_requests_per_minute: int = 30
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @field_validator("initial_admin_telegram_id", mode="before")
    @classmethod
    def _empty_int_to_none(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        """Явные origins из CORS_ORIGINS + origin из PUBLIC_BASE_URL (с портом)."""
        items: list[str] = []
        for item in self.cors_origins.split(","):
            value = item.strip().rstrip("/")
            if value and value not in items:
                items.append(value)
        base = urlsplit(self.public_base_url.strip())
        if base.scheme and base.netloc:
            origin = f"{base.scheme}://{base.netloc}"
            if origin not in items:
                items.append(origin)
        return items

    @property
    def telegram_bot_id(self) -> int | None:
        raw = self.telegram_bot_token.strip().split(":", 1)[0]
        try:
            return int(raw) if raw else None
        except ValueError:
            return None


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
