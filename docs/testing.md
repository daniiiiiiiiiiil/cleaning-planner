# Проверка качества

## Окружение проверки

- Windows, Python 3.14.8, виртуальное окружение `backend` (`requirements-dev.txt`), PostgreSQL 18.4
  (локальный тестовый кластер, порт 55432, БД `office_dev` и `office_test`), Node.js 26.15.1,
  Bun 1.3.14, Google Chrome (headless через playwright-core).
- Версии основных пакетов: FastAPI 0.168.4, SQLAlchemy 2.1.10, psycopg 3.3.10, Alembic 1.20.1,
  aiogram 3.34.0, APScheduler 3.11.4, Pydantic 2.14.4, React 18.3.1, Vite 6.4.6,
  TanStack Query 5.108.9, Tailwind CSS 3.4.19.
- Docker Desktop в этом окружении запущен. Фактический `docker compose up -d --build api bot scheduler web`
  выполнен 22.12.2026; `docker compose config --quiet` — код 0. Сервисы: `db`, `backup`, `api`, `bot`,
  `scheduler`, `web`, `ap-proxy`. `api` healthy, `web` отвечает по HTTPS (порты 80/443), `bot` и
  `scheduler` работают через `http://ap-proxy:8080`; том `pgdata` с рабочей БД не удалялся.

## Автотесты Backend

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://office:office@127.0.0.1:55432/office_test'
.\.venv\Scripts\python.exe -m pytest backend\tests -q -p no:cacheprovider
```

Результат последнего запуска: **58 passed** (40.44 s). Тесты используют только БД, имя которой
оканчивается на `_test`; conftest принудительно подставляет `TEST_DATABASE_URL` и проверяет это имя.
Каждый тест начинает с TRUNCATE + идемпотентный bootstrap первого администратора.

| Файл | Что проверяется |
|---|---|
| `test_smoke.py` | health, вход первого администратора из `.env`, пустой шаблон, разовая уборка |
| `test_auth_users.py` | только приглашённые; 403/410 дословно; подпись, срок, повтор Telegram; одноразовость и 7 дней приглашения; уникальность/длина имён; отзыв сессии, 30-дневная скользящая сессия; роли (только своя, последний обладатель, первый обладатель через SYSTEM_ADMIN); отключение/включение; интерфейс блокера оборудования; подключение бота и метка «бот не подключён»; маскирование токенов в логах |
| `test_template_checklist.py` | CRUD зон/пунктов, лимиты, дубли, перестановка, конфликт версий; запрет шаблона сотруднику; снимок сегодня и его неизменность после правки шаблона; отметки, комментарии, статус «Идёт», завершение с подтверждением, исправление с сохранением автора/времени, зелёный/жёлтый/красный, автоматическое закрытие и «Не проведена»; нельзя перенести сегодняшнюю, нельзя отменить после отметок |
| `test_executors_links.py` | приглашение исполнителя в бота, Start, ввод имени, одноразовость, срок 7 дней, уникальность имени; привязка Telegram ID/Chat ID; ссылка только у конкретного исполнителя и уборки, в БД только хеш; отметки и завершение по ссылке; «чужой день», отмена сегодняшней, отзыв и перевыпуск ссылок; сообщения и статусы доставки; замена исполнителя и старая ссылка |
| `test_schedule.py` | границы дат ±366, пустой шаблон, занятая дата, отмена освобождает дату, запреты переноса/отмены, снимок при переносе на сегодня, создание снимка в 00:00, пересчёт `reminder_due_at` при смене времени/назначении |
| `test_repeat.py` | окно 56 дней, одно сообщение с днями недели, исполнитель по умолчанию, ручная замена сохраняется, перенос делает уборку разовой, остановка повтора, старт/стоп/возврат дней, `repeat_skip_dates`, ежедневное добавление в 00:05, пропуск занятой даты |
| `test_notifications_jobs.py` | текст напоминания «Завтра…»/«Сегодня…», получатели только активные с ботом, одно на уборку, идемпотентность; 3 попытки с интервалом 60 с и `failed`; «Напоминание не дошло до 2 человек» и «Уведомление исполнителю не дошло»; отмена/перенос после и до напоминания |
| `test_calendar_report.py` | создание/обновление/удаление события без чтения; недоступность и повтор через 10 минут; ручное удаление не восстанавливается; отчёт: 30 дней, 1–366, три счетчика, формула доли, округление, сортировка, переименованный пункт как новый |
| `test_misc.py` | идемпотентность bootstrap; HTTP 429 и `Retry-After` при ограничении частоты |
| `test_telegram_login_link.py` (новый) | deep-link: создание ссылки и `t.me/…?start=login_…`, в БД только SHA-256; статус pending; подтверждение ботом; привязка Telegram ID/Chat ID и автоматическая `bot_connected`; одноразовость подтверждения и опроса; TTL и истечение до/после подтверждения; отмена, неизвестный токен, disabled; вход существующего; новая сотрудница по приглашению → форма имени → chat_id из заявки; повторный опрос, logout и отзыв |
| `test_ru_startup.py` (новый) | приоритет прокси и маскирование; `AiohttpSession(proxy=…)`/`Bot` (mock/actual session attrs); connectivity-проверка через явный прокси и `trust_env=False`, сетевые ошибки без токена/пароля; unauthorized/not_configured; `resolver`/`$api_upstream` в обоих nginx-конфигах; HTTP_ONLY в entrypoint/Dockerfile; `PUBLIC_BASE_URL` с портом/без; CORS-нормализация; JSON сервисного аккаунта; `/api/health/full` с Telegram/Google/outbox/heartbeat, `degraded`, без утечки секретов; маскирование `/bot<id>:<token>` и `://user:pass@` |

Дополнительно вручную проверена схема Alembic: новая миграция
`9f2c4b7a1d10_telegram_login_requests`: `upgrade head` → `downgrade -1` → `upgrade head` на локальной
PostgreSQL 18; локальная БД `office_ui` для UI-теста создана с нуля через `alembic upgrade head`.

## Сборка Frontend

```powershell
cd frontend
bun run build   # tsc --noEmit && vite build
```

Результат финальной пересборки: 98 модулей, `dist/index.html` 0.67 kB, CSS 32.20 kB, JS 304.30 kB
(gzip 88.70 kB), `tsc --noEmit` без ошибок, Vite build 8.45 s. В `frontend/src`, `dist` и `index.html`
нет `telegram.org`, `TelegramAuthButton`, `Telegram.Login` или `Telegram.WebApp` (grep пуст).

## UI-сквозная проверка в headless Chrome

Запускались локально API (uvicorn на `127.0.0.1:8000` с чистой БД `office_ui`, `alembic upgrade head`
и bootstrap тестового администратора) и Vite dev на `127.0.0.1:5173` (proxy `/api`). Playwright
`chromium` (системный Chrome, headless, viewport 390×844, русская локаль). Вход выполнялся новым
deep-link способом; подтверждение Start имитировалось вызовом того же `handle_bot_start` в отдельном
процессе с реальной тестовой БД. Сценарий и **32 успешные проверки** (прежний smoke — 28):

1. Экран входа содержит кнопку «Войти через Telegram». Клик → `POST /api/auth/login-link` → карточка
   «Подтвердите вход в Telegram»; href кнопки «Открыть Telegram» начинается с
   `https://t.me/office_test_bot?start=login_…`, токен длиной ≥30, показан таймер. Сделан скриншот
   ожидания. После `handle_bot_start` с тем же токеном сайт сам (без reload и без ручного запроса
   сессии) получает HttpOnly-cookie и открывает главную. Проверено, что браузер не сделал ни одного
   запроса к `telegram.org`.
2. Через интерфейс «Шаблон» добавлена зона «Кухня» и два пункта (диалоги,
   «Отмена»/«Сохранить», ожидание ответа сервера).
3. В «Расписании» через «Добавить дату» создана уборка на сегодня; открыт чек-лист по ссылке
   «Открыть чек-лист»; счётчик «выполнено 0 из 2».
4. Первая галочка → «выполнено 1 из 2» и статус «Идёт»; добавлен комментарий; нажата «Уборка
   завершена»; показан диалог «Не отмечено пунктов: 1. Завершить?» с кнопками «Да»/«Отмена»; после
   «Да» — «Уборка завершена в 20:35».
5. «Исправить» → «Режим исправления» → вторая галочка → «выполнено 2 из 2», появилась строка
   «Исправлено: …»; «Готово».
6. «История»: день 22 декабря имеет зелёный кружок с галочкой; клик открывает чек-лист выбранного
   дня; кнопка «Отчёт» открывает отчёт, счётчики и пустой список пропусков отображаются.
7. «Профиль»: имя, роли, «Изменить имя», «Подключить бота», «Люди»; «Люди»: «Пригласить», список,
   роли; «Исполнители»: «Добавить исполнителя» и ссылка `https://t.me/office_test_bot?start=exec_…`
   в диалоге; «Настройки напоминания» и «Состояние системы» открываются.
8. На ширине 360 px проверены `/`, `/template`, `/schedule`, `/history`, `/profile`, `/people`,
   `/executors`: горизонтальная прокрутка равна 0 на всех.
9. Ошибок `pageerror` нет; ошибки консоли приложения отсутствуют. Проверка «0 запросов к
   telegram.org» пройдена (внешний скрипт больше не подключается).

Скриншоты 16 экранов — [docs/screenshots](screenshots): `01-login.png`,
`01a-telegram-deeplink-pending.png`, `02-main-empty.png`, `03-template.png`, `04-schedule.png`,
`05-checklist-empty.png`, `06-checklist-completed.png`, `07-checklist-corrected.png`,
`08-history.png`, `09-report.png`, `10-profile.png`, `11-people.png`, `12-executors.png`,
`13-executor-invite.png`, `14-reminder-settings.png`, `15-system.png`.

Ограничение UI-smoke: настоящий Telegram-аккаунт не нажимал Start в этом прогоне (использован
тестовый токен). Подтверждение прошло через тот же обработчик `/start login_…` и ту же БД; реальная
сессия после этого получена браузером автоматически. Отправка сообщений ботом/планировщиком в этом
UI-прогоне не запускалась — она покрыта backend-тестами с тестовым отправителем, а живой `getMe` и
polling бота отдельно проверены на Docker-стеке (ниже).

## Проверка на реальном Docker-стеке с данными из `.env`

Секреты из `.env` не выводились в отчёт и не попали в файлы проверки. Стек развёрнут 22.12.2026
(Москва, около 23:30–23:45): `docker compose -f docker-compose.yml up -d --build api bot scheduler web`.
`docker compose ps`: `api` — healthy, `web` — Up на 80/443, `bot`, `scheduler`, `db`, `backup`,
`ap-proxy` — Up; healthcheck `api` использует быстрый `/api/health`.

Что подтверждено вживую:

- `GET https://localhost/api/health` (через Nginx с переменной `$api_upstream`) → 200
  `{"status":"ok","database":"ok"}`; тот же ответ для `https://local.tgtest.com` (имя резолвится в
  127.0.0.1). Nginx не падает без заранее поднятого `api`.
- `GET https://localhost/api/health/full` → 200, `status=degraded` по одной внешней причине:
  `telegram_api.ok=true`, `status=ok`, `bot_username=cleaning_planners_bot`, `proxy=http://ap-proxy:8080`,
  latency около 1.8 с (реальный `getMe` через цепочку aiogram/proxy);
  `google_service_account.ok=true` (файл существует, JSON валиден, тип service_account);
  `google_calendar.ok=false`, `status=not_found`; `outbox` пуст (все счётчики 0), heartbeat
  планировщика содержит `telegram_ok=true`.
- `docker compose logs bot` после перезапуска: `Telegram proxy enabled: http://ap-proxy:8080`,
  `Telegram API доступен через прокси http://ap-proxy:8080: @cleaning_planners_bot (…)`,
  `Run polling for bot @cleaning_planners_bot id=8599941632`. `scheduler` показывает те же proxy/API
  строки; его тики идут (`Фоновый проход завершён: …`). Это доказывает, что старых жалоб на
  недоступность Telegram больше нет именно на live-контейнерах, а не только в mocks.
- Почему календарь `not_found`: e-mail сервисного аккаунта (`client_email_masked` в health) не добавлен
  в доступ к календарю `GOOGLE_CALENDAR_ID`. Дополнительно выполнен только `calendarList.list`
  сервисного аккаунта (чтение списка календарей, не событий) — **0 календарей**. Приложение тут ни при
  чём: нужно в Google Calendar открыть настройки календаря → «Доступ для конкретных пользователей» →
  добавить этот e-mail с правом изменять события. До этого синхронизация и `events.insert` не
  запускались; health честно показывает `degraded`, а не скрывает проблему.
- Живой API входа: `POST https://localhost/api/auth/login-link` → 200, ссылка
  `https://t.me/cleaning_planners_bot?start=login_…` (токен не печатался), TTL 600 с;
  `GET /api/auth/login-link/<token>` → 200 `pending`; `POST …/cancel` → 200 `{"ok":true}`; повторный
  GET → 410 «Ссылка для входа отменена. Получите новую на сайте.». Публичная конфигурация отдаёт
  `telegram_login_enabled=true`, TTL и интервал опроса. Полный вход реального пользователя требует,
  чтобы владелец реального Telegram-аккаунта нажал Start по живой ссылке; этого действия за него не
  выполняли. Подтверждение и выдача сессии проверены UI-сценарием выше через тот же обработчик
  `handle_bot_start` и тот же тип БД.
- Инцидент безопасности, найденный на живом стеке: httpx на INFO печатал URL с токеном
  `/bot<id>:<secret>/getMe`. После исправления добавлено маскирование в `mask_tokens`, логи httpx
  переведены на WARNING, существующие строки в `logs/backend/backend.log`, `logs/bot/bot.log`,
  `logs/scheduler/scheduler.log` очищены. Повторная проверка: реальный secret из `.env` не найден ни в
  одном файле `logs/**`; после перезапуска контейнеров токен в логах также отсутствует.
- Nginx HTTP-режим: `nginx -t` проходит для обоих вариантов (HTTP-конфиг без сертификатов и HTTPS с
  `./certs`); временный контейнер `office-cleaning-web` с `HTTP_ONLY=true` в сети
  `office-cleaning_default` на `127.0.0.1:18080` ответил `GET /api/health` → 200 и `GET /` → 200
  (HTML без `telegram.org`), после чего был остановлен/удалён. Рабочий HTTPS-стек не менялся.

## Бэкап и восстановление

Локально (PostgreSQL 18, бинарники `pg_dump`/`pg_restore`/`psql`):

1. `pg_dump -Fc --no-owner --no-privileges office_dev` → `backups/office-local-check.dump` (65 274 байта).
2. Создана отдельная БД `office_restore_verified`; выполнен
   `pg_restore --no-owner --no-privileges --exit-on-error -d office_restore_verified <dump>` — код 0.
3. Контрольные количества (источник / восстановленная копия совпали):

   | Показатель | office_dev | office_restore_verified |
   |---|---|---|
   | users | 1 | 1 |
   | cleanings | 1 | 1 |
   | cleaning_items | 2 | 2 |
   | template_zones | 1 | 1 |
   | notifications | 0 | 0 |
   | alembic_version | 1 | 1 |

Рабочая БД при проверке не перезаписывалась. В Docker-стороне для этой же цели предусмотрен
`scripts/restore_backup_check.sh` (временная БД `office_restore_check`). Проверка выполнена на
PostgreSQL 18; в compose используется PostgreSQL 16, где `pg_dump`/`pg_restore` той же версии 16.
