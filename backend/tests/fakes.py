from __future__ import annotations

from dataclasses import dataclass

from app.services.calendar_sync import CalendarEventGone


@dataclass
class SentMessage:
    chat_id: int
    text: str
    message_id: int


class FakeSender:
    """Управляемый Telegram-отправитель без сети."""

    def __init__(self, fail_counts: dict[int, int] | None = None, always_fail: set[int] | None = None):
        self.messages: list[SentMessage] = []
        self.fail_counts = dict(fail_counts or {})
        self.always_fail = set(always_fail or set())
        self.calls: list[tuple[int, str]] = []

    async def send(self, chat_id: int, text: str) -> int:
        self.calls.append((chat_id, text))
        if chat_id in self.always_fail:
            raise RuntimeError("Telegram is unavailable")
        remaining = self.fail_counts.get(chat_id, 0)
        if remaining > 0:
            self.fail_counts[chat_id] = remaining - 1
            raise RuntimeError("Telegram is unavailable")
        message = SentMessage(chat_id=chat_id, text=text, message_id=len(self.messages) + 1)
        self.messages.append(message)
        return message.message_id


class FakeCalendarGateway:
    def __init__(self):
        self.events: dict[str, dict] = {}
        self.created: list[tuple[str, str]] = []
        self.updated: list[tuple[str, str]] = []
        self.deleted: list[str] = []
        self.missing: set[str] = set()
        self.fail_next: Exception | None = None

    async def create_event(self, cleaning) -> str:
        if self.fail_next is not None:
            exc, self.fail_next = self.fail_next, None
            raise exc
        event_id = f"event-{cleaning.id}"
        self.events[event_id] = {
            "date": cleaning.date.isoformat(),
            "start_time": cleaning.start_time.isoformat(),
            "place": cleaning.place,
            "cleaning_id": cleaning.id,
        }
        self.created.append((event_id, cleaning.date.isoformat()))
        return event_id

    async def update_event(self, event_id: str, cleaning) -> None:
        if self.fail_next is not None:
            exc, self.fail_next = self.fail_next, None
            raise exc
        if event_id in self.missing:
            raise CalendarEventGone()
        self.events[event_id] = {
            "date": cleaning.date.isoformat(),
            "start_time": cleaning.start_time.isoformat(),
            "place": cleaning.place,
            "cleaning_id": cleaning.id,
        }
        self.updated.append((event_id, cleaning.date.isoformat()))

    async def delete_event(self, event_id: str) -> None:
        if self.fail_next is not None:
            exc, self.fail_next = self.fail_next, None
            raise exc
        if event_id in self.missing:
            raise CalendarEventGone()
        self.events.pop(event_id, None)
        self.deleted.append(event_id)
