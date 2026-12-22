from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.config import settings

MONTHS_GENITIVE = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]
WEEKDAYS_FULL = [
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
]
WEEKDAYS_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAYS_DATIVE_PLURAL = [
    "понедельникам",
    "вторникам",
    "средам",
    "четвергам",
    "пятницам",
    "субботам",
    "воскресеньям",
]

UTC = timezone.utc


def now_utc() -> datetime:
    return datetime.now(UTC)


def company_tz() -> ZoneInfo:
    return ZoneInfo(settings.company_timezone)


def to_local(value: datetime | None = None) -> datetime:
    value = value or now_utc()
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(company_tz())


def local_now() -> datetime:
    return to_local(now_utc())


def local_today() -> date:
    return local_now().date()


def local_date(value: datetime) -> date:
    return to_local(value).date()


def local_midnight_utc(day: date) -> datetime:
    """00:00 компании на указанную дату, выраженное в UTC."""
    local = datetime.combine(day, time(0, 0), tzinfo=company_tz())
    return local.astimezone(UTC)


def local_dt_utc(day: date, hour: int, minute: int = 0) -> datetime:
    local = datetime.combine(day, time(hour, minute), tzinfo=company_tz())
    return local.astimezone(UTC)


def day_month(value: date) -> str:
    return f"{value.day} {MONTHS_GENITIVE[value.month - 1]}"


def day_month_year(value: date) -> str:
    return f"{day_month(value)} {value.year}"


def time_hm(value: datetime) -> str:
    return to_local(value).strftime("%H:%M")


def local_time_label(value: datetime) -> str:
    return to_local(value).strftime("%H:%M")


def checked_label(name: str, checked_at: datetime | None, cleaning_date: date) -> str | None:
    if not name or checked_at is None:
        return None
    local = to_local(checked_at)
    if local.date() == cleaning_date:
        return f"{name}, {local.strftime('%H:%M')}"
    return f"{name}, {day_month(local.date())}, {local.strftime('%H:%M')}"


def correction_label(name: str, corrected_at: datetime | None) -> str | None:
    if not name or corrected_at is None:
        return None
    local = to_local(corrected_at)
    return f"Исправлено: {name}, {day_month(local.date())}, {local.strftime('%H:%M')}"


def completion_label(completion_type: str | None, completed_at: datetime | None) -> str | None:
    if completion_type == "auto":
        return "Уборка закрыта автоматически в конце дня"
    if completion_type == "manual" and completed_at is not None:
        return f"Уборка завершена в {to_local(completed_at).strftime('%H:%M')}"
    return None


def plural_ru(number: int, one: str, few: str, many: str) -> str:
    n = abs(number) % 100
    if 11 <= n <= 19:
        return many
    n = n % 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def people_after(number: int) -> str:
    # В ТЗ закреплён пример «Напоминание не дошло до 2 человек».
    return "человека" if number % 10 == 1 and number % 100 != 11 else "человек"


def weekdays_phrase(days: list[int] | tuple[int, ...] | set[int]) -> str:
    ordered = sorted(set(days))
    names = [WEEKDAYS_DATIVE_PLURAL[d] for d in ordered if 0 <= d <= 6]
    if not names:
        return ""
    if len(names) == 1:
        return f"по {names[0]}"
    return "по " + ", ".join(names[:-1]) + " и " + names[-1]


def parse_date(value: str) -> date:
    """ISO-дата; ошибка обрабатывается вызывающим сервисом."""
    return date.fromisoformat(value)


def add_days(value: date, days: int) -> date:
    return value + timedelta(days=days)
