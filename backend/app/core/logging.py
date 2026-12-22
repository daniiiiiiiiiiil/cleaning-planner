from __future__ import annotations

import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler

from app.config import settings

# Токены в ссылках и deep-link не должны попадать в технические логи.
_MASK_PATTERNS = [
    re.compile(r"(?P<prefix>start=(?:exec_|connect_)?)(?P<token>[A-Za-z0-9_-]{16,})"),
    re.compile(
        r"(?P<prefix>/(?:api/auth/login-link|e|invite|executor-link)/)(?P<token>[A-Za-z0-9_-]{16,})"
    ),
    # Токен бота в URL Telegram Bot API: /bot<id>:<secret>/getMe и т.п.
    re.compile(r"(?P<prefix>/bot\d+:)(?P<token>[A-Za-z0-9_-]{10,})"),
    re.compile(r"(?P<prefix>(?:token|hash|init_data)=)(?P<token>[^\s&]+)"),
    # Учётные данные в URL прокси: scheme://user:password@host
    re.compile(r"(?P<prefix>://[^/\s:@]+:)(?P<token>[^@\s]+)(?=@)"),
    re.compile(r"(?P<prefix>Bearer\s+)(?P<token>[A-Za-z0-9._~+/=-]{16,})"),
]


def mask_tokens(text: str) -> str:
    result = text
    for pattern in _MASK_PATTERNS:
        result = pattern.sub(lambda m: m.group("prefix") + "***", result)
    return result


class TokenMaskFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            masked = mask_tokens(message)
            if masked != message:
                record.msg = masked
                record.args = ()
        except Exception:
            pass
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": mask_tokens(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = mask_tokens(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def configure_logging(service: str) -> None:
    """JSON-логи в logs/<service>/ с суточной ротацией; не в БД."""
    base = os.path.join(settings.log_dir, service)
    try:
        os.makedirs(base, exist_ok=True)
    except OSError:
        base = os.path.join(os.getcwd(), "logs", service)
        os.makedirs(base, exist_ok=True)
    path = os.path.join(base, f"{service}.log")
    handler = TimedRotatingFileHandler(path, when="midnight", backupCount=30, encoding="utf-8")
    handler.setFormatter(JsonFormatter())
    handler.addFilter(TokenMaskFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # В консоль контейнера — тоже JSON, чтобы docker logs были читаемыми.
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(JsonFormatter())
    stream.addFilter(TokenMaskFilter())
    root.addHandler(stream)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    # httpx/httpcore логируют URL запросов на INFO — не даём им печатать токены и шум healthcheck.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
