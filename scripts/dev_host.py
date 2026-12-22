#!/usr/bin/env python3
"""Локальный запуск API без Docker (альтернатива для отладки).

На Windows psycopg AsyncConnection требует SelectorEventLoop, поэтому здесь
политика переключается до создания event loop. В Docker (Linux) это не нужно.

Пример:
    .venv\\Scripts\\python.exe scripts\\dev_host.py
переменные окружения можно задать в корневом .env (DATABASE_URL на localhost:55432).
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

import uvicorn  # noqa: E402


def selector_loop_factory():
    """Фабрика цикла для uvicorn на Windows (psycopg async не работает с Proactor)."""
    return asyncio.SelectorEventLoop()


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        log_level="warning",
        # На Windows uvicorn 0.58 в режиме auto выбирает ProactorEventLoop;
        # psycopg async с ним не работает, поэтому передаём свою фабрику цикла.
        loop="scripts.dev_host:selector_loop_factory" if sys.platform == "win32" else "auto",
    )
