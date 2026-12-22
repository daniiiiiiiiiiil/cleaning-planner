# Офис-бот — система уборки офиса

Рабочий продукт по промпту «офисная система и уборка» и двум PDF-источникам:

- [Общее для офисных систем](Общее_для_офисных_систем.pdf) — люди, вход, роли, бот, общие правила экранов;
- [Чек-лист уборки](Чек-лист_уборки.pdf) — процесс уборки от напоминания до отчёта;
- [Промпт офисная система и уборка](Промпт_офисная%20система%20и%20уборка.docx) — стек, изменения раздела 3 об исполнителях, требования.

Реализованы **Backend (FastAPI), Telegram-бот (aiogram), Scheduler (APScheduler), веб-приложение
(React + TypeScript + Vite + TanStack Query + Tailwind CSS), Nginx с HTTPS, PostgreSQL, резервное
копирование и Google Calendar**.

![Чек-лист дня](docs/screenshots/06-checklist-completed.png)

Больше экранов — в [docs/screenshots](docs/screenshots). Полная трассировка требований —
[docs/requirements.md](docs/requirements.md), принятые решения — [docs/decisions.md](docs/decisions.md),
результаты проверок — [docs/testing.md](docs/testing.md).

## Возможности

- Вход сотрудников через Telegram **по одноразовой deep-link ссылке в бота** (без Telegram Login
  Widget, без скриптов с `telegram.org` и без привязки домена в BotFather). Ссылка входа ведёт в
  бота, после Start сайт сам получает сессию; новые сотрудники приходят по приглашению (7 дней).
  Сессии 30 дней с последнего действия, с отзывом.
- Особые роли: «Ответственный за уборку», «Ответственный за закупки», «Администратор учёта»;
  `SYSTEM_ADMIN` — техническая роль подрядчика. Управление людьми, защита последнего обладателя,
  отключение и включение, интерфейс проверки закреплённой техники.
- Исполнители — отдельные люди без входа в веб-приложение: одноразовая ссылка в бота → Start → имя
  (2–60 символов, без повторов). Отзыв и выдача новых персональных ссылок.
- Шаблон уборки: зоны и пункты, добавление, переименование, удаление, перестановка, ограничения и
  проверка повторов. Снимок шаблона создаётся в 00:00 дня уборки (или сразу при назначении на сегодня)
  и больше не меняется.
- Расписание: разовые даты, один повтор по дням недели на 56 дней вперёд, ежедневное добавление
  в 00:05, пропуск занятых/отменённых/перенесённых дат, остановка повтора, смена дней, перенос и отмена.
- Назначение исполнителя: на разовую уборку, исполнитель по умолчанию для повтора, ручная замена в
  отдельной уборке (сохраняется при смене исполнителя по умолчанию).
- Уведомления через PostgreSQL-outbox: три попытки с интервалом в минуту, пометки «Напоминание не
  дошло до N человек» и «Уведомление исполнителю не дошло». Тексты из ТЗ сохранены дословно.
- Персональные ссылки исполнителей: случайный токен, в БД только SHA-256; чек-лист открывается
  только в день уборки; предусмотрены сообщения для другого дня, отмены и отозванной ссылки.
- Чек-лист: галочки, комментарии до 300 символов, автор и время, статусы «Запланирована» → «Идёт» →
  «Завершена»/«Не проведена»/«Отменена», ручное и автоматическое закрытие, исправления завершённой
  уборки с сохранением прежнего автора и времени.
- История месяца с цветами и значками, выбор нового дня вместо отменённого, отчёт за 1–366 дней с
  долей пропусков, округлением и сортировкой.
- Google Calendar: один общий календарь, событие «Уборка офиса» на весь день; только запись, без
  чтения; ретраи каждые 10 минут и пометка «Не синхронизировано».
- JSON-логи с ротацией и маскированием токенов (включая токен бота в URL Telegram API и пароли
  прокси), ограничение частоты запросов, RBAC и защита от IDOR, оптимистические версии (первый
  победил, второй видит текущее состояние).
- Прокси для Telegram в bot/scheduler/healthcheck, сервис `ap-proxy` в Compose и расширенная
  диагностика `/api/health/full` (Telegram через прокси, JSON Google-аккаунта, доступ к календарю
  без чтения событий, очередь уведомлений).
- Ежедневная резервная копия PostgreSQL с хранением 30 дней и проверенным восстановлением.

## Архитектура

Модульный монолит: бизнес-логика в `backend/app/services`, модели SQLAlchemy — в `app/models.py`,
HTTP-слой — в `app/api`, бот и планировщик вызывают те же сервисы.

```
Браузер (deep-link через бота)     Telegram Bot API             Google Calendar API
        │ HTTPS                         │ ▲                            ▲
        ▼                               ▼ │                            │
┌───────────────┐   /api   ┌──────────────────────────┐        ┌──────────────┐
│ Nginx (HTTPS) │─────────▶│ API: FastAPI + сервисы   │        │  Scheduler   │
│ + React SPA   │          └───────────┬──────────────┘        │ APScheduler  │
└───────────────┘                      │                       └──────┬───────┘
                                       ▼                              │
                                ┌──────────────────────────┐          │
                                │ PostgreSQL 16            │◀─────────┤
                                │ users, sessions, roles,  │          │
                                │ executors, invitations,  │          │
                                │ template, cleanings,     │          │
                                │ items, notifications…    │          │
                                └──────────────────────────┘          │
                                       ▲                              │
                                       │                       ┌──────┴───────┐
                                       └───────────────────────│ Bot: aiogram │
                                                               └──────────────┘
```

- `api` — FastAPI, миграции Alembic и идемпотентный `app.bootstrap` при старте.
- `bot` — один «Офис-бот»: `/start` с deep-link (`login_…` — одноразовый вход сотрудника,
  `exec_…` — приглашение исполнителя, `connect_…` — подключение бота сотрудником), ввод имени
  исполнителя. Бот и `scheduler` работают с Telegram через `AiohttpSession(proxy=…)`.
- `scheduler` — APScheduler с тиком каждые 10 секунд: закрытие прошедшего дня, создание чек-листов в
  00:00, добавление даты повтора в 00:05, напоминания и задания, доставка outbox, синхронизация календаря.
  Все операции идемпотентны и догоняют пропущенное после перезапуска; состояние — в PostgreSQL.
- `web` — Nginx: HTTPS (или HTTP-режим для локального `localhost`), SPA и reverse proxy `/api/`.
  Имя `api` резолвится динамически через `resolver 127.0.0.11` и `$api_upstream`, поэтому Nginx не
  падает с «host not found in upstream "api"» при старте, если API ещё не появился в DNS.
- `ap-proxy` — HTTP-прокси `ginuerzh/gost` для Telegram: слушает `http://ap-proxy:8080` и передаёт
  запросы в SOCKS5 VPN на хосте (`AP_PROXY_UPSTREAM`, по умолчанию `socks5://host.docker.internal:10808`).
- `backup` — `pg_dump` раз в сутки, хранение 30 дней.
- Redis не используется: очереди и состояние доставки хранятся в PostgreSQL.

Основные таблицы: `users`, `user_roles`, `user_sessions`, `staff_invitations`,
`pending_registrations`, `telegram_login_requests`, `telegram_auth_nonces`, `bot_connect_tokens`, `executors`,
`executor_invitations`, `executor_access_links`, `template_state`, `template_zones`, `template_items`,
`schedule_settings`, `reminder_settings`, `repeat_skip_dates`, `cleanings`, `cleaning_items`,
`notifications`, `service_heartbeats`. Схема создаётся миграциями
[`5d9f4eb03323_initial_schema.py`](backend/alembic/versions/5d9f4eb03323_initial_schema.py) и
[`9f2c4b7a1d10_telegram_login_requests.py`](backend/alembic/versions/9f2c4b7a1d10_telegram_login_requests.py).

## Быстрый запуск через Docker Compose

Требуются Docker Desktop (или Docker Engine + Compose v2), настроенный Telegram-бот и доступ к
`api.telegram.org` напрямую или через прокси (см. «Запуск в России»).

```powershell
Copy-Item .env.example .env
# откройте .env и заполните TELEGRAM_BOT_TOKEN, TELEGRAM_BOT_USERNAME,
# INITIAL_ADMIN_TELEGRAM_ID (числовой ID), при необходимости PUBLIC_BASE_URL
docker compose up --build
```

После сборки откройте **https://localhost** (или адрес из `PUBLIC_BASE_URL`). При первом запуске контейнер `web` создаёт
самоподписанный сертификат в `./certs/server.crt` и `./certs/server.key`; для локального запуска
подтвердите предупреждение браузера. Для production положите туда настоящие сертификаты
(например, Let's Encrypt) и перезапустите `web`; `TLS_SAN`/`TLS_CN` нужны только для самоподписанного.
Если самоподписанный сертификат или localhost неудобны, используйте локальный HTTP-режим из
раздела «Запуск в России».

Что произойдёт при первом запуске:

1. `db` поднимает PostgreSQL 16 с volume `pgdata`.
2. `api` применяет `alembic upgrade head`, идемпотентно создаёт первого администратора из `.env`,
   особые роли, singleton-настройки и запускается на 8000 (наружу не опубликован).
3. `bot` и `scheduler` стартуют после healthcheck API, при старте проверяют доступность
   `api.telegram.org` через прокси и работают с той же бизнес-логикой.
4. `web` публикует 80 (редирект на HTTPS) и 443.
5. `backup` начинает ежедневно сохранять дампы в `./backups`.

Остановить: `docker compose down` (данные в `pgdata` и `./backups` сохраняются). Полный сброс:
`docker compose down -v` (удалит volume БД; дампы в `./backups` останутся).

В этом окружении Docker-стек собран и перезапущен: `api`, `db`, `web`, `bot`, `scheduler`,
`ap-proxy`, `backup` запущены; `/api/health` отвечает 200. `bot` и `scheduler` при старте пишут в
лог «Telegram proxy enabled: http://ap-proxy:8080» и «Telegram API доступен через прокси…».
Подробности реальных проверок (включая состояние Google Calendar) — в [docs/testing.md](docs/testing.md).

### Переменные окружения

Полный список с комментариями — в [.env.example](.env.example). Ключевые:

| Переменная | Назначение |
|---|---|
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `DATABASE_URL` | PostgreSQL; пароль должен совпадать в `POSTGRES_PASSWORD` и `DATABASE_URL` |
| `COMPANY_TIMEZONE` | единый часовой пояс компании, по умолчанию `Europe/Moscow` |
| `PUBLIC_BASE_URL` | внешний адрес, можно с портом (`https://office.ru`, `https://office.ru:8443`, `http://localhost:8080`); из него строятся ссылки-приглашения и ссылки исполнителей |
| `CORS_ORIGINS` | разрешённые origins; origin из `PUBLIC_BASE_URL` добавляется автоматически, хвостовой `/` обрезается |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` | токен и username (без `@`) одного «Офис-бота» |
| `TELEGRAM_LOGIN_TTL_SECONDS`, `TELEGRAM_LOGIN_POLL_INTERVAL_MS` | срок одноразовой ссылки входа через бота (600 с) и частота опроса сайтом (2000 мс); можно уменьшить TTL для тестов |
| `TELEGRAM_PROXY`, `HTTPS_PROXY`, `HTTP_PROXY`, `ALL_PROXY` | прокси для Telegram; приоритет `TELEGRAM_PROXY` → `HTTPS_PROXY` → `HTTP_PROXY` → `ALL_PROXY`; пустой `TELEGRAM_PROXY=` отключает прокси |
| `AP_PROXY_UPSTREAM` | SOCKS5-апстрим для `ap-proxy` (по умолчанию `socks5://host.docker.internal:10808`) |
| `TELEGRAM_AUTH_MAX_AGE_SECONDS` | срок данных устаревшей проверки Telegram Login Widget / initData (в интерфейсе не используется), по умолчанию 300 с |
| `INITIAL_ADMIN_TELEGRAM_ID`, `INITIAL_ADMIN_FULL_NAME`, `INITIAL_ADMIN_ENABLED` | первый администратор; создаётся идемпотентно |
| `INITIAL_ADMIN_IS_SYSTEM_ADMIN`, `INITIAL_ADMIN_GRANT_CLEANING_RESPONSIBLE` | техническая роль и первая роль «Ответственный за уборку» для первого администратора (см. решения) |
| `SESSION_TTL_DAYS`, `SESSION_COOKIE_SECURE`, `SESSION_COOKIE_NAME` | сессия (30 дней с последнего действия); cookie HttpOnly; для http-режима `SESSION_COOKIE_SECURE=false` |
| `GOOGLE_CALENDAR_ID`, `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_HEALTH_TIMEOUT_SECONDS` | общий календарь и JSON сервисного аккаунта; можно оставить пустыми |
| `SCHEDULER_TICK_SECONDS`, `NOTIFICATION_MAX_ATTEMPTS`, `NOTIFICATION_RETRY_SECONDS`, `CALENDAR_RETRY_MINUTES` | параметры фоновых задач (по умолчанию 10 с, 3, 60 с, 10 мин) |
| `RATE_LIMIT_ENABLED`, `RATE_LIMIT_REQUESTS_PER_MINUTE`, `RATE_LIMIT_AUTH_REQUESTS_PER_MINUTE` | ограничение частоты запросов |
| `BACKUP_INTERVAL_SECONDS`, `BACKUP_RETENTION_DAYS` | резервные копии (по умолчанию 86400 с, 30 дней) |
| `TLS_CN`, `TLS_SAN` | параметры самоподписанного сертификата для локального HTTPS |
| `HTTP_ONLY`, `HTTP_PORT`, `HTTPS_PORT` | локальный HTTP-режим Nginx (без TLS) и проброс портов; по умолчанию `false`, 80, 443 |

Секреты хранятся только в `.env`/`./secrets`, в репозиторий не коммитятся. `.env.example` безопасен.

### Telegram

1. Создайте бота у `@BotFather`, скопируйте токен в `TELEGRAM_BOT_TOKEN`, имя (без `@`) — в
   `TELEGRAM_BOT_USERNAME`.
2. **Вход на сайт — по одноразовой deep-link ссылке в бота.** На экране входа нажмите «Войти через
   Telegram»: сайт запросит `POST /api/auth/login-link`, покажет кнопку «Открыть Telegram» и откроет
   `https://t.me/<bot>?start=login_<случайный токен>`. Нажмите в боте **Start** — бот подтвердит вход,
   а сайт сам получит сессию (опрос статуса раз в 2 секунды). Ссылка действует 600 секунд, используется
   один раз, в БД хранится только SHA-256 токена; её можно отменить кнопкой «Отмена». После входа
   Telegram ID и Chat ID привязываются к сотруднику автоматически. Для этого **не нужны** Telegram
   Login Widget, скрипты `telegram.org`, Mini App и настройка домена в `@BotFather` (`/setdomain`).
   API старого входа (`POST /api/auth/telegram`) оставлен только для совместимости; интерфейс его не
   вызывает.
3. Первый сотрудник — владелец из `.env` (`INITIAL_ADMIN_TELEGRAM_ID`). Он входит на сайте по
   deep-link и сразу видит разделы ответственного за уборку. Кнопка «Подключить бота» в профиле
   остаётся для входа другим способом / на случай, если Chat ID ещё не привязан.
4. Остальных сотрудников приглашайте на экране «Люди» → «Пригласить»; ссылка одноразовая, 7 дней.
5. На экране «Исполнители» → «Добавить исполнителя» получите deep-link в бота. Исполнитель нажимает
   Start и вводит имя; после этого он появляется в списке и доступен для назначения.

Без `TELEGRAM_BOT_TOKEN` контейнер `bot` остаётся запущенным в режиме ожидания (пишет причину в
heartbeat и лог, не опрашивает Telegram), а вход через Telegram на сайте работать не будет — заполните
токен. API, планировщик и веб-интерфейс при этом поднимаются.

## Запуск в России

### 1. Вход через бота, а не через Login Widget

Сайт больше не загружает `telegram.org/js/telegram-web-app.js`, не показывает iframe Login Widget и
не зависит от домена, указанного в BotFather. Поэтому ошибка **Bot domain invalid** к новому входу
не относится. Если она появилась, браузер использует старую сборку или старую страницу: пересоберите
`web` (`docker compose up -d --build web`), обновите страницу с очисткой кэша (Ctrl+F5).

Как проходит вход:

1. браузер → `POST /api/auth/login-link` (наш API, без `telegram.org`) → ссылка `t.me/…?start=login_…`;
2. пользователь открывает Telegram и нажимает Start в боте;
3. бот подтверждает одноразовую заявку; сайт опрашивает `GET /api/auth/login-link/<token>` и получает
   HttpOnly-cookie сессии;
4. новый сотрудник без записи в «Людях» после Start получает форму имени — только если у него есть
   действующее приглашение. Без приглашения будет «Доступ только для сотрудников офиса».

TTL ссылки — `TELEGRAM_LOGIN_TTL_SECONDS` (по умолчанию 600 с), частота опроса —
`TELEGRAM_LOGIN_POLL_INTERVAL_MS` (2000 мс). Повторное использование ссылки, отмена и истечение TTL
дают отдельные понятные сообщения. Для входа публичный HTTPS-домен не требуется: достаточно, чтобы
браузер открывал сайт, а сервер мог достучаться до `api.telegram.org` (напрямую или через прокси).

### 2. Прокси для Telegram

Команде из России нужен исходящий доступ к `api.telegram.org`. Он есть у VPN/прокси на хосте, но
контейнеры его не наследуют автоматически. В `docker-compose.yml` уже есть сервис **`ap-proxy`**
(`ginuerzh/gost`): он принимает HTTP-прокси-запросы на `http://ap-proxy:8080` и передаёт их в
SOCKS5-прокси на хосте — по умолчанию `socks5://host.docker.internal:10808`. Поэтому:

- включите VPN-клиент на хосте и разрешите его локальному SOCKS5-входу (обычно `127.0.0.1:10808`)
  принимать подключения из Docker (в VPN-клиенте — «разрешить LAN» / аналог, если есть);
- если порт VPN другой, задайте в `.env` `AP_PROXY_UPSTREAM=socks5://host.docker.internal:<порт>`
  и перезапустите `ap-proxy` (`docker compose up -d ap-proxy`);
- переменная `TELEGRAM_PROXY` по умолчанию равна `http://ap-proxy:8080` и передаётся `api`, `bot`,
  `scheduler`. Если нужен внешний прокси, укажите, например,
  `TELEGRAM_PROXY=http://user:password@proxy.example:3128` (пароль остаётся только в `.env`).
  Поддерживается также цепочка fallback: `TELEGRAM_PROXY` → `HTTPS_PROXY` → `HTTP_PROXY` → `ALL_PROXY`;
  пустое `TELEGRAM_PROXY=` отключает прокси (тогда Telegram должен быть доступен напрямую);
- `bot` и `scheduler` создают `AiohttpSession(proxy=…)` и `Bot(…, session=…)` через одну фабрику;
  `api` при `/api/health/full` проверяет `getMe` тем же прокси. Пароль прокси и токен бота в логах
  маскируются; сырой токен в лог не пишется;
- при старте в логах: `Telegram proxy enabled: http://ap-proxy:8080` и `Telegram API доступен …
  @<botusername>`, либо понятная ошибка «Telegram API недоступен … проверьте TELEGRAM_PROXY/HTTPS_PROXY,
  контейнер ap-proxy и VPN/исходящий прокси хоста». Проверить TCP-вход VPN на хосте можно PowerShell:
  `Test-NetConnection 127.0.0.1 -Port 10808`; порт `ap-proxy` снаружи не публикуется.

### 3. Nginx: API может появиться позже

В обоих конфигах Nginx (`frontend/nginx.conf` для HTTPS и `frontend/nginx.http.conf` для HTTP)
используются `resolver 127.0.0.11 valid=10s ipv6=off;`, `set $api_upstream http://api:8000;` и
`proxy_pass $api_upstream;`. Имя `api` резолвится Docker DNS во время запроса, а не при старте
Nginx — ошибка `host not found in upstream "api"` ушла. После правки конфигурации пересоберите
только web: `docker compose up -d --build web`; смотрите `docker compose logs --tail=50 web` и
`docker compose ps`.

### 4. Локальный HTTP-режим и настройка адресов

Для локального запуска без самоподписанного сертификата и предупреждений браузера есть готовый
[.env.local-http.example](.env.local-http.example). Скопируйте его в `.env` (сохранив текущие секреты,
если они уже есть) и поднимите стек:

```powershell
Copy-Item .env.local-http.example .env
docker compose up -d --build
Start-Process http://localhost:8080
```

В этом режиме: `HTTP_ONLY=true` (Nginx берёт `nginx.http.conf` без TLS), `HTTP_PORT=8080`,
`HTTPS_PORT=8443`, `PUBLIC_BASE_URL=http://localhost:8080`, `CORS_ORIGINS=http://localhost:8080`,
`SESSION_COOKIE_SECURE=false`. Для HTTPS-режима, наоборот, `SESSION_COOKIE_SECURE=true`, а
`PUBLIC_BASE_URL`/`CORS_ORIGINS` должны совпадать с фактической схемой, доменом и портом (origin из
`PUBLIC_BASE_URL` подставляется в CORS автоматически). Схема важна: с `http://` cookie с флагом
`Secure` браузер не отправит.

Адрес сайта и домен бота — разные вещи. Новый deep-link вход не требует, чтобы сайт был доступен по
публичному HTTPS. Если `PUBLIC_BASE_URL` указывает на `https://local.tgtest.com`, этот домен должен
резолвиться в `127.0.0.1` **на машине браузера**: запись в `C:\Windows\System32\drivers\etc\hosts`
нужно сохранять из блокнота, запущенного от имени администратора; проверка —
`Resolve-DnsName local.tgtest.com` (должен вернуть `127.0.0.1`). Если прав администратора нет,
просто откройте `https://localhost` (сертификат из `./certs` содержит этот SAN) или используйте
локальный HTTP-режим выше — для входа через бота ни `local.tgtest.com`, ни hosts не нужны.

Для удалённого доступа нужен публичный HTTPS-адрес. Его можно получить через **Cloudflare Tunnel**
или **ngrok** (варианты, а не основной способ): направьте туннель на `http://127.0.0.1:80` для HTTPS
стека либо на ваш `HTTP_PORT` для HTTP, затем пропишите выданный `https://…` в `PUBLIC_BASE_URL` и
`CORS_ORIGINS`, перезапустите `api`/`web`. Быстрый туннель ngrok меняет адрес при перезапуске — не
забудьте обновить `.env`. Для постоянного запуска лучше собственный домен и настоящий сертификат в
`./certs/server.crt` + `server.key` (или внешний reverse proxy с TLS).

### 5. Диагностика одного взгляда

`GET /api/health` — быстрый liveness для Docker healthcheck (PostgreSQL). `GET /api/health/full` —
расширенная публичная диагностика без авторизации и без секретов:

- `telegram_api`: `ok`, `status` (`ok` / `unauthorized` / `timeout` / `network_error` / …), `proxy`
  (без логина/пароля), `bot_username`, задержка; учитывает тот же прокси, что бот и scheduler;
- `google_service_account`: наличие файла, валидность JSON, тип `service_account`, маска e-mail;
- `google_calendar`: доступность через `calendars.get` (метаданные) — **события не читаются**;
- `outbox`: счётчики `pending`/`sent`/`failed`/`cancelled`, число готовых к отправке и самая старая
  ожидающая запись;
- `services`: heartbeat бота и планировщика.

Ответ приходит с HTTP 200; общий `status` равен `ok` или `degraded`. `degraded` будет, например,
если Telegram недоступен, сервисный аккаунт Google невалиден, календарь не открыт сервисному
аккаунту или в outbox есть `failed`. Открыть можно в браузере `https://localhost/api/health/full`
(подтвердить самоподписанный сертификат) либо из Python:

```powershell
.\.venv\Scripts\python.exe -c "import httpx, json; print(json.dumps(httpx.get('https://localhost/api/health/full', verify=False, timeout=30, trust_env=False).json(), ensure_ascii=False, indent=2))"
```

Если `telegram_api.status = network_error` — проверьте VPN/порт 10808 и `ap-proxy`; `unauthorized` —
`TELEGRAM_BOT_TOKEN`; `google_service_account.status = file_missing` — файл ключа и его монтирование
`./secrets:/app/secrets:ro`; `google_calendar.status = not_found` — календарь не открыт сервисному
аккаунту (см. раздел Google Calendar ниже). Логи без секретов: `docker compose logs --tail=100 bot
scheduler api web`.

### Google Calendar (необязательно)

1. Создайте сервисный аккаунт в Google Cloud, включите Calendar API, скачайте JSON-ключ в
   `secrets/google-service-account.json` (папка уже смонтирована в контейнеры как `/app/secrets`).
2. В Google Calendar откройте настройки общего календаря → доступ для конкретных пользователей →
   добавьте e-mail сервисного аккаунта с правом изменять события. Адрес аккаунта виден в JSON
   (`client_email`) или замаскированно в `/api/health/full` → `google_service_account.client_email_masked`.
   Если календарь не расшарен, диагностика покажет `google_calendar.status = not_found` (сервисный
   аккаунт не видит календарь), а уборки останутся «Не синхронизировано». Одного `GOOGLE_CALENDAR_ID`
   недостаточно — нужен доступ именно этому сервисному аккаунту.
3. Укажите `GOOGLE_CALENDAR_ID` (обычно e-mail/id календаря) и при необходимости путь
   `GOOGLE_SERVICE_ACCOUNT_FILE`; перезапустите `scheduler`.

Интеграция только пишет: `insert` события «Уборка офиса» на весь день, меняет дату при переносе и
удаляет при отмене. Список событий не читается; событие, удалённое/передвинутое вручную, не
восстанавливается. Если интеграция не настроена или недоступна, у уборки стоит «Не синхронизировано»,
а планировщик повторяет попытку каждые 10 минут. Детерминированный `event.id` делает повторный insert
безопасным при потере ответа.

## Роли и доступ

- **Сотрудник** — войти можно только по одноразовому приглашению или если уже есть в списке людей.
  Видит главную, историю, чек-лист только для чтения; после входа через бота его Chat ID уже
  привязан для напоминаний (для входа иным способом есть кнопка «Подключить бота»). Особых прав нет.
- **Ответственный за уборку** — шаблон, расписание, повтор, настройки напоминания, исполнители,
  назначение/перенос/отмена, исправление завершённых уборок, отчёт; в день уборки может отмечать
  пункты и завершать её. В интерфейсе видит соответствующие разделы на главной.
- **Ответственный за закупки**, **Администратор учёта** — особые роли человека; в этом продукте
  участвуют в управлении людьми (приглашения, имена, отключение/включение, выдача/снятие только
  своей роли), а модули закупок и оборудования не реализованы.
- **SYSTEM_ADMIN** — техническая роль подрядчика: назначает первого обладателя особой роли, только
  пока у роли нет ни одного обладателя, и смотрит «Состояние системы». Не обходит правила ролей.
- **Исполнитель** — не сотрудник: в списке «Люди» его нет, входа в веб-приложение и напоминаний
  сотрудников ему не положено; только персональная ссылка на чек-лист конкретной уборки.
- На экране «Люди» — алфавитный список, роли, «бот не подключён», кнопки «Пригласить»,
  «Изменить имя», «Отключить»/«Включить», переключатели доступных смотрящему ролей. Защищён
  последний обладатель: «Сначала назначьте другого человека на эту роль». Отключённый не входит и не
  получает сообщений; история и отметки сохраняются под его прежним именем.

## Пользовательский сценарий

1. Администратор из `.env` нажимает «Войти через Telegram», открывает бота и нажимает Start; сайт
   сам получает сессию. В «Шаблоне» добавляет зоны и пункты.
2. В «Расписании» создаёт разовую уборку кнопкой «Добавить дату» или задаёт повтор по дням недели,
   выбирает исполнителя (или оставляет «Исполнитель не назначен»). При выборе исполнителя по умолчанию
   для повтора ему приходит одно сообщение с днями недели.
3. В «Исполнителях» нажимает «Добавить исполнителя», отправляет одноразовую ссылку бота. Исполнитель
   открывает её, нажимает Start, вводит имя — появляется в списке.
4. В день уборки ответственный открывает чек-лист с главной («Открыть чек-лист») или из истории.
   Исполнитель открывает свою персональную ссылку — она работает только в день этой уборки.
5. Отметки сохраняют имя автора и время; первая галочка или комментарий переводят уборку в «Идёт».
   Кнопка «Уборка завершена» при пропусках спрашивает «Не отмечено пунктов: N. Завершить?».
6. В «Истории» — календарь месяца с цветами и значками, исправление завершённой уборки ответственным
   («Исправить»): прежние автор и время сохраняются, добавляется «Исправлено: Олег, 18 января, 10:15».
7. «Отчёт» на экране «История» — за 30 дней по умолчанию (1–366 дней), три итоговых числа и строки
   вида «Кухня · Вымыть холодильник · 3 из 3 · 100 %» по убыванию доли.

Тексты сообщений и подписей из ТЗ сохранены дословно (см. `app/core/constants.py`,
`app/services/notifications.py`). Там, где ТЗ не задавало формулировку, выбраны короткие нейтральные
сообщения; они собраны в [docs/decisions.md](docs/decisions.md).

## Разработка без Docker

Нужны Python 3.12+ (проверялось на 3.14), PostgreSQL 14+ (проверялось на 18), Node.js 20+ или Bun.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt

# PostgreSQL: создайте БД office_dev и office_test, задайте DATABASE_URL в корневом .env
cd backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m app.bootstrap
cd ..

# API для Windows: важна selector-фабрика цикла (psycopg async не работает с ProactorEventLoop)
.\.venv\Scripts\python.exe scripts\dev_host.py

# В другом терминале — фронтенд (Vite проксирует /api на http://127.0.0.1:8000)
cd frontend
bun install          # или npm install
bun run dev          # http://127.0.0.1:5173
```

Для локального http поставьте в `.env` `SESSION_COOKIE_SECURE=false`, `PUBLIC_BASE_URL=http://127.0.0.1:5173`.
В Linux/в Docker `scripts/dev_host.py` — обычный запуск uvicorn; `loop=auto` с uvloop.

Тесты (только отдельная БД, имя обязано оканчиваться на `_test`):

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://office:ПАРОЛЬ@127.0.0.1:5432/office_test'
.\.venv\Scripts\python.exe -m pytest backend\tests -q -p no:cacheprovider
```

Подробности и результаты — [docs/testing.md](docs/testing.md).

## Резервное копирование и восстановление

- Сервис `backup` запускает `scripts/backup_loop.sh`: `pg_dump --format=custom` сразу при старте и
  далее каждые `BACKUP_INTERVAL_SECONDS`, файлы `backups/office-YYYYMMDD-HHMMSS.dump`, хранение
  `BACKUP_RETENTION_DAYS` (30 дней).
- Проверка восстановления **не перезаписывает рабочую БД**: создаётся временная база.

```sh
docker compose exec backup sh /scripts/restore_backup_check.sh /backups/office-YYYYMMDD-HHMMSS.dump
```

Скрипт проверяет читаемость дампа, создаёт `office_restore_check`, восстанавливает его
`pg_restore --exit-on-error` и печатает контрольные количества записей и наличие `alembic_version`.
Фактическая проверка на этом окружении описана в [docs/testing.md](docs/testing.md): дамп рабочей
`office_dev` восстановлен в `office_restore_verified`, количества совпали.

## Логи, безопасность, надёжность

- JSON-логи: `logs/backend/backend.log`, `logs/bot/bot.log`, `logs/scheduler/scheduler.log`
  (ежедневная ротация, 30 файлов), каталог `logs/` смонтирован volume. Токены и ссылки маскируются
  фильтром `app.core.logging.mask_tokens`; события отправки пишутся в PostgreSQL (`notifications`), а
  не в логи.
- Пароли и токены — только в `.env` / `./secrets`; в репозитории только `.env.example`.
- Сессия: случайный токен в HttpOnly cookie, в БД только SHA-256; скользящий срок 30 дней с
  последнего действия; отзыв при выходе, отключении сотрудника, истечении.
- Основной вход — одноразовая deep-link заявка: в БД только SHA-256 токена, TTL, статусы
  `pending → confirmed → consumed` (или `cancelled`/`expired`/`denied`); подтверждение от бота
  привязывает Telegram ID и Chat ID, сессия выдаётся ровно один раз; повторная заявка/отмена/отзыв
  сессии проверяются тестами. Устаревший API Telegram Login Widget / initData остался для
  совместимости: HMAC на сервере, `auth_date`, nonce в БД; веб-интерфейс его не использует.
- `PUBLIC_BASE_URL` можно указывать с портом; origin из него автоматически добавляется в
  `CORS_ORIGINS`, хвостовые слэши нормализуются.
- RBAC проверяется на каждом эндпоинте; сотрудник не может читать/менять чужие управленческие
  данные и отмечать пункты; исполнитель по ссылке видит только чек-лист своей уборки в её день.
- Ограничение частоты запросов — middleware на IP (общий и отдельный для входов/приглашений).
- Одновременное редактирование: версии сущностей; первый победил, второй получает 409 и текст
  «Данные уже изменили. Показано текущее состояние», клиент обновляет данные.
- Все фоновые операции идемпотентны: `reminder_sent_at`, `executor_task_sent_at`, уникальные
  `dedupe_key` уведомлений, условные обновления и `FOR UPDATE SKIP LOCKED`. После перезапуска
  планировщик догоняет пропущенные даты и рассылки.
- Фронтенд опрашивает открытые экраны каждые 5 секунд (чужие изменения видны не позже 10 секунд),
  своё действие инвалидирует кэш и обновляет экран сразу. При обрыве связи мутация не применяется,
  показывается «Нет связи, изменение не сохранено»; кнопки блокируются на время запроса.
- Интерфейс на русском, мобильный от 360 px (проверено отсутствие горизонтальной прокрутки),
  диалоги имеют «Отмена», подтверждения — «Да»/«Отмена».

## Структура репозитория

```
backend/
  app/
    api/         # FastAPI-роуты и зависимости
    bot/         # aiogram-бот (inbound)
    scheduler/   # APScheduler (outbound, фоновые задачи)
    services/    # доменная логика (auth, users, executors, template, schedule, cleanings, notifications, calendar, diagnostics…)
    core/        # константы, время, валидация, безопасность, логирование, rate limit, telegram_network
    main.py, models.py, db.py, config.py, bootstrap.py
  alembic/       # env.py + миграции (initial schema + telegram_login_requests)
  tests/         # 58 pytest-тестов (API, deep-link вход, прокси, nginx, health, фоновые задачи, календарь)
frontend/
  src/pages/     # экраны: вход, главная, профиль, люди, шаблон, расписание, исполнители, история, отчёт, чек-лист…
  src/components/# UI-примитивы, иконки, CleaningView, TelegramDeepLinkLogin, Toast
  src/lib/       # API-клиент, типы, даты, React Query-хуки
  nginx.conf, nginx.http.conf, docker-entrypoint.sh, Dockerfile
scripts/
  backup_loop.sh, restore_backup_check.sh, dev_host.py
docs/
  requirements.md, decisions.md, testing.md, screenshots/
docker-compose.yml, .env.example, .env.local-http.example, README.md
```

## Лицензии и внешние условия

Код написан для задачи; используется открытые библиотеки (FastAPI, SQLAlchemy, aiogram, APScheduler,
React, TanStack Query, Vite, Tailwind CSS и др.) по их лицензиям. Telegram и Google Calendar требуют
собственных учётных данных; их доступность зависит от внешних сервисов. Открытые вопросы из PDF
(канал уведомлений, кто отвечает за персональные данные и т. п.) остаются организационными
решениями заказчика и зафиксированы в [docs/decisions.md](docs/decisions.md).
