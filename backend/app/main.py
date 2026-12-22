from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.cookies import set_session_cookie
from app.api.routes_auth import router as auth_router
from app.api.routes_cleaning import router as cleaning_router
from app.api.routes_public import router as public_router
from app.api.routes_users import router as users_router
from app.config import settings
from app.core.errors import ApiError, api_error_handler
from app.core.logging import configure_logging
from app.core.ratelimit import RateLimitMiddleware
from app.db import engine

logger = logging.getLogger("app.main")


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging("backend")
    logger.info("Офис-бот API запущен")
    yield
    await engine.dispose()


app = FastAPI(
    title="Офис-бот — уборка офиса",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


@app.exception_handler(ApiError)
async def _api_error_handler(request: Request, exc: ApiError):
    return await api_error_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def _validation_error_handler(request: Request, exc: RequestValidationError):
    logger.info("Ошибка валидации запроса %s %s: %s", request.method, request.url.path, exc.errors())
    return JSONResponse(
        status_code=422,
        content={"detail": "Проверьте правильность заполнения полей."},
    )


@app.exception_handler(Exception)
async def _unhandled_error_handler(request: Request, exc: Exception):
    logger.exception("Необработанная ошибка %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Внутренняя ошибка сервера."})


app.add_middleware(RateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def refresh_session_cookie(request: Request, call_next):
    response = await call_next(request)
    raw = getattr(request.state, "refreshed_session_token", None)
    if raw:
        set_session_cookie(response, raw)
    return response


app.include_router(auth_router)
app.include_router(users_router)
app.include_router(cleaning_router)
app.include_router(public_router)


@app.get("/")
async def root():
    return {"app": "Офис-бот", "docs": "/api/docs"}
