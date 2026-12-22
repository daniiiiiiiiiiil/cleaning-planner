from __future__ import annotations

import re
from datetime import date, datetime

from app.core.errors import ApiError

_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def clean_text(value: str | None) -> str:
    """Убирает пробелы по краям до проверки и сохранения."""
    return (value or "").strip()


def name_key(value: str) -> str:
    """Ключ сравнения имён: без учёта регистра и лишних пробелов."""
    return " ".join(value.casefold().split())


def require_length(
    value: str,
    field: str,
    min_len: int,
    max_len: int,
    *,
    unit: str = "символов",
) -> str:
    cleaned = clean_text(value)
    if len(cleaned) < min_len or len(cleaned) > max_len:
        if min_len == max_len:
            raise ApiError(422, f"{field}: не больше {max_len} {unit}")
        raise ApiError(422, f"{field}: от {min_len} до {max_len} {unit}")
    return cleaned


def require_comment(value: str | None) -> str:
    cleaned = clean_text(value)
    if len(cleaned) > 300:
        raise ApiError(422, "Комментарий: не больше 300 символов")
    return cleaned


def parse_hhmm(value: str) -> int:
    raw = (value or "").strip()
    if not _HHMM_RE.match(raw):
        raise ApiError(422, "Время отправки: формат ЧЧ:ММ")
    hours, minutes = raw.split(":")
    return int(hours) * 60 + int(minutes)


def format_hhmm(total_minutes: int) -> str:
    return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def parse_iso_date(value: str, field: str = "Дата") -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except (TypeError, ValueError) as exc:
        raise ApiError(422, f"{field}: формат ГГГГ-ММ-ДД") from exc


def parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)
