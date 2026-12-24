# Проверка качества

## Окружение проверки

- Windows, Python 3.14.8, виртуальное окружение `backend` (`requirements-dev.txt`), PostgreSQL 18.4
  (локальный тестовый кластер, порт 55432, БД `office_dev` и `office_test`), Node.js 26.15.1,
  Bun 1.3.14, Google Chrome (headless через playwright-core).
- Версии основных пакетов: FastAPI 0.168.4, SQLAlchemy 2.1.10, psycopg 3.3.10, Alembic 1.20.1,
  aiogram 3.34.0, APScheduler 3.11.4, Pydantic 2.14.4, React 18.3.1, Vite 6.4.6,
  TanStack Query 5.108.9, Tailwind CSS 3.4.19.
- Docker Desktop в этом окружении доступен. В раунде 2 проверены `docker compose up -d --build` на
  чистом volume и на отдельно восстановленном volume со схемой/данными текущей версии (подробности
  в разделе «Раунд 2» ниже). Старый раздел этого файла описывает первый прогон; актуальные
  результаты — в конце.

## Автотесты Backend

```powershell
$env:TEST_DATABASE_URL='postgresql+psycopg://office:office@127.0.0.1:55432/office_test'
.\.venv\Scripts\python.exe -m pytest backend\tests -q -p no:cacheprovider
```

Результат последнего запуска (раунд 5): **63 passed, 1 deselected** (34.44 s) при исключении единственного
устаревшего Google Calendar-теста, который создаёт две уборки на дату (его менять запрещено условием
задачи; полный прогон без исключения — 63 passed, 1 failed, падает только он). Тесты используют только БД, имя которой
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
| `test_calendar_report.py` | создание/обновление/удаление события без чтения; недоступность и повтор через 10 минут; ручное удаление не восстанавливается; отчёт: 30 дней, 1–366, три счетчика, агрегированная формула доли по пунктам, округление, сортировка, переименованный пункт как новый |
| `test_misc.py` | идемпотентность bootstrap; HTTP 429 и `Retry-After` при ограничении частоты |

Дополнительно вручную проверена схема Alembic: `upgrade head` → `downgrade base` → `upgrade head`.

## Сборка Frontend

```powershell
cd frontend
bun run build   # tsc --noEmit && vite build
```

Результат финальной пересборки: 98 модулей, `dist/index.html` 0.75 kB, CSS 32.40 kB, JS 303.36 kB
(gzip 88.56 kB), сборка 3.49 s без ошибок TypeScript.

## UI-сквозная проверка в headless Chrome

Запускались локально API (uvicorn на `127.0.0.1:8000`) и Vite dev (на `127.0.0.1:5173` с proxy
`/api`), вход выполнялся настоящим POST `/api/auth/telegram` с корректно подписанными данными
тестового бота; cookie HttpOnly далее использовалась браузером. Сценарий и **28 успешных проверок**:

1. Экран входа содержит кнопку «Войти через Telegram»; вход с подписанными данными — 200.
2. Главная открылась; через интерфейс «Шаблон» добавлена зона «Кухня» и два пункта (диалоги,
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
9. Ошибок `pageerror` нет; ошибки консоли приложения отсутствуют (отфильтрованы только внешние
   запросы к telegram.org, которые в тестовом стенде могут не загрузиться).

Скриншоты 15 экранов — [docs/screenshots](screenshots): `01-login.png`, `02-main-empty.png`,
`03-template.png`, `04-schedule.png`, `05-checklist-empty.png`, `06-checklist-completed.png`,
`07-checklist-corrected.png`, `08-history.png`, `09-report.png`, `10-profile.png`, `11-people.png`,
`12-executors.png`, `13-executor-invite.png`, `14-reminder-settings.png`, `15-system.png`.

Ограничение UI-smoke: Telegram-виджет и реальная отправка сообщений в Telegram в этом прогоне не
нажимались (внешний Telegram недоступен для тестового токена); логика бота и отправщика проверена
backend-тестами с тестовым отправителем, а UI-авторизация — реальным запросом к API.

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

## Раунд 2: новые требования

### Автотесты

- **53 passed** (`pytest backend/tests -o addopts='' -q -p no:cacheprovider`, 39.54 с финального прогона).
  Базовые 38 тестов сохранены (включая `test_bot_login.py`, он не менялся по смыслу), конфликтующие
  старые ожидания обновлены под новые правила: несколько уборок на дату, точная копия запрещена,
  placeholder ссылки, per-template reminders, отчёт по каждой уборке, повтор как серия.
- Новые файлы: `test_stage1_fixes.py` (7 тестов: scheduler proxy, Nginx mask, placeholder/retry,
  завершённая уборка на главной, активные роли, перенос задания, статические frontend-проверки),
  `test_new_requirements.py` (4: типы приглашений и права; несколько шаблонов и выбор шаблона;
  несколько уборок/точная копия/сообщение с деталями; per-template reminders, выбранные получатели,
  отмена/перенос только получившим), `test_new_history_report_calendar.py` (4: цвета и список дня,
  отчёт по каждой уборке, тело события, отдельные события на две уборки одного дня).
- `test_repeat.py` переписан под новые серии (независимость, stop без удаления/отмены, отмена по
  одной, count 1..100, пропуск занятого слота). `test_schedule.py`, `test_calendar_report.py`,
  `test_executors_links.py` обновлены только там, где новое требование меняет ожидание
  (несколько уборок, сообщение с деталями, placeholder, отчёт).
- `docker compose config --quiet` exit 0 для рабочего и для двух изолированных test-проектов.

### Frontend

- `bun run build` (`tsc --noEmit && vite build`): 98 модулей, `dist/index.html` 0.76 kB,
  CSS 31.54 kB, JS 316.65 kB (gzip 91.27 kB), сборка ~4.4 с, ошибок TypeScript нет.
- UI smoke round-2 (headless Chrome, 390×844, чистый API `office_ui_round2c` + Vite):
  **16 OK**. Проверено: `bot_login` (сайт → бот → подтверждение «это я» → автоматическая сессия,
  без регрессии старого входа); создание второго шаблона с зоной/пунктом и сохранение «Основного»;
  уборка с шаблоном/временем/местом; повтор на 2 уборки; остановка повтора не удаляет уже созданные
  уборки; напоминание по шаблону с выбранным получателем; оба типа ссылок в «Людях»; главная
  показывает две сегодняшние уборки, завершённая остаётся с «Открыть чек-лист»; история дня
  открывает список из двух; отчёт запрашивается не реже раза в 10 с (фактически каждые 5 с);
  при принудительном обрыве запроса детали чек-лист остаётся на экране и показывает
  «Нет связи, изменение не сохранено». `pageerror` нет; отфильтрованы только ожидаемые
  `Failed to load resource` (401 до входа и намеренный abort).
- Новые скриншоты (8): [round2-01-main-empty.png](screenshots/round2-01-main-empty.png),
  [round2-02-schedule-templates-repeats.png](screenshots/round2-02-schedule-templates-repeats.png),
  [round2-03-reminder-template.png](screenshots/round2-03-reminder-template.png),
  [round2-04-people-invite-types.png](screenshots/round2-04-people-invite-types.png),
  [round2-05-main-multiple-today.png](screenshots/round2-05-main-multiple-today.png),
  [round2-06-history-day-list.png](screenshots/round2-06-history-day-list.png),
  [round2-07-report.png](screenshots/round2-07-report.png),
  [round2-08-cleaning-offline.png](screenshots/round2-08-cleaning-offline.png).
  Исходники smoke-скриптов — в игнорируемой `.ui-test/`; скриншоты скопированы в docs.

### Alembic и перенос данных

- Новая цепочка: `a1b2c3d4e5f6` (bot_login, не менялась) → `b2c3d4e5f6a7` (data-only scrubbing
  открытых ссылок в notifications.text) → `c3d4e5f6a7b8` (multi-template/schedule/repeats/reminders).
- Чистая локальная БД `office_ui_round2c`: `alembic upgrade head` с нуля прошёл все 4 ревизии;
  bootstrap создал администратора и шаблон «Основной»; UI smoke работал на этой БД.
- Реалистичная БД «текущей версии»: из временного worktree коммита `5495007` (ветка bogdan) поднята
  схема `a1b2`, bootstrap, созданы: пользователь, шаблон «Кухня» (зона/пункт), исполнитель,
  уборка на сегодня и старое уведомление с открытой ссылкой. После новых миграций: шаблон
  «Основной»/версия сохранены, зона привязана к шаблону, уборка получила `template_id=1`,
  `09:00`, `Офис`, reminder row привязан к шаблону, уведомление содержит `{{executor_link}}`
  (raw `/e/…` больше нет). Дополнительно после миграции создан новый шаблон и новая
  reminder-настройка — значит, serial-последовательности после rename/insert подняты корректно
  (первая попытка выявила `UniqueViolation pk_template_state/id=1`; в миграцию добавлены `setval`,
  повтор с чистой копии прошёл). `alembic downgrade` на этой копии (до добавления новых данных)
  также проверялся.
- Дамп с русскими данными/телеграм-настройками не выводился в отчёт и не попадал в документацию.

### Docker Compose и Nginx (реальные контейнеры)

- Для проверки использованы изолированные project name/volume/ports; рабочий volume не удалялся.
  **Чистая БД:** `docker compose -p office-cleaning-verify-clean … up -d --build` (temp override
  ports 18080/18443, тестовый env без реального токена) — все 7 сервисов Up, `api` healthy,
  `web` отвечает `https://localhost:18443/api/health` 200, revision `c3…`, один шаблон/один
  пользователь. **База текущей версии:** в отдельный volume восстановлена старая схема/данные
  bogdan (`a1b2`; из-за формата дампа PG18 → PG16 использован plain SQL с удалением только
  PG18-настроек `transaction_timeout`/`\restrict`), затем `up -d --build` — `api` штатно применил
  `b2`/`c3`, revision `c3…`, старая уборка/шаблон/reminder сохранены, notification scrubbed,
  `/api/health` 200. Проверочные стеки после теста остановлены и их volume удалены.
- Основной volume оказался на промежуточной ревизии `9f2c4b7a1d10` (из прошлой незакоммиченной
  версии; не ветка bogdan). Сделан дамп `backups/office-before-bogdan-round2.dump` (77 400 байт),
  вручную добавлена таблица `bot_login_requests` по `a1b2` и `alembic_version` переведён на
  `a1b2c3d4e5f6`; затем `docker compose up -d --build` применил новые миграции. Итог: revision
  `c3…`, `cleanings=32`, `notifications=23`, `users=1` сохранены, `cleaning_templates`
  «Основной» создан, raw-ссылок в notifications 0, `/api/health` 200, scheduler пишет
  `Telegram proxy enabled: http://ap-proxy:8080`. Старая `telegram_login_requests` оставлена
  безвредным архивом. После пересборки main-стека bot и scheduler пишут `Telegram proxy enabled`;
  основной бот с реальным токеном перешёл в `Run polling …` (через ap-proxy), scheduler продолжает
  тики без ошибок.
- **Найденный и исправленный дефект Nginx:** сначала `map $uri` и стандартный `access_log` давали
  сырой токен в логе; `$uri` после `try_files` становится `/index.html`, а базовый nginx.conf
  пишет вторым логгером с `$request`. Исправлено на `map $request_uri`, а Dockerfile комментирует
  стандартный `access_log` в `/etc/nginx/nginx.conf`. После пересборки live web: запросы
  `/e/LEAK…`, `/executor-link/LEAK…`, `/api/public/executor-link/LEAK…` дают только
  `… /e/***`, `… /executor-link/***`, `… /api/public/executor-link/***`; сырого токена в логе нет.

### Что не проверялось в этом раунде

- Реальная доставка сообщения в Telegram-чат и реальная запись события в Google Calendar не
  проверялись: изолированные Docker-стеки запускались с пустым Telegram-токеном/Google ID,
  а pytest использует FakeSender/FakeCalendarGateway. При этом main-стек после пересборки
  с рабочим `.env` реально запустил polling бота через `ap-proxy` (подтверждено логом
  `Run polling …`); формат события проверен unit-тестом, внешний Google API — нет.
- Проверка «БД текущей версии» делалась на отдельной копии-дампе, а не на рабочем volume
  пользователя; рабочий volume был дополнительно переведён после резервной копии (см. выше).
- Скорость/нагрузка при 100 повторах и очень больших шаблонах не замерялись; ограничения
  количества (1..100) и длины текста проверены валидацией/тестами.

## Раунд 3: приглашения в боте, подключение и оболочка-календарь

### Автотесты и сборка

- **60 passed** (`pytest tests -o addopts='' -q -p no:cacheprovider`, 262.49 с на финальном прогоне, 116.79 с на предыдущем; локальный PostgreSQL 18
  на отдельном кластере порт 55433, БД `office_test`). Предыдущие 53 сценария сохранены/адаптированы,
  добавлено 7 тестов в `backend/tests/test_bot_registration_connection.py`: bot-регистрация с ролью и
  chat_id, существующий пользователь без дубля, отключённый не включается, bot_login сразу сохраняет
  chat_id, обычная GET-ссылка подключения и идемпотентный повторный Start, понятный лог
  `TelegramConflictError`, frontend-контракт частоты опроса/ссылки. В `test_auth_users.py` сценарии
  веб-приглашений заменены на bot-first; `test_new_requirements.py` использует `accounting_admin`
  вместо удалённой роли; старые статические проверки `MainPage`/`dayQuery` переориентированы на
  `CalendarPage`/`byDate`.
- **Фронтенд:** `bun run build` (`tsc --noEmit && vite build`) exit 0: 101 модуль,
  `dist/index.html` 0.76 kB, CSS 33.79 kB, JS 323.48 kB (gzip 93.96 kB), сборка 33.31 с.
- **UI smoke round-3:** 31 OK, 6 скриншотов (`docs/screenshots/round3-*.png`). Покрыто: шесть вкладок
  ответственного, `aria-current` активной, верхние «Профиль»/«Выйти», 42 ячейки месяца, инверсия
  сегодня, панель дня, пустой баннер шаблона, панель напоминания, создание уборки из панели дня,
  вкладка чек-листа, круглый чекбокс, белая карточка без старого градиента, подтверждение пропусков
  «Не отмечено пунктов: 1. Завершить?», «Исправить», отчёт с тремя счётчиками и строкой
  «Кухня · Протереть стол · 1 из 1 · 100 %», две колонки, панели повторов/напоминаний через query,
  исполнители, «Люди» без формы приглашения, отсутствие «закупок», «Приглашения» отдельным экраном
  (не вкладка), ссылка `t.me/...?...start=invite_...`, регистрация обычного сотрудника по этой
  ссылке через bot helper, его вход, только вкладки «Календарь»/«Чек-лист», скрытая кнопка
  приглашений, профиль «Бот подключён» без отдельной кнопки после входа через бота, выход.
  `pageerror` нет; ожидаемые 401 на экране входа/внешний telegram-web-app.js не считаются ошибками UI.
- **Найденный во время smoke и исправленный дефект:** `TelegramAuthButton` держал нестабильный
  `onAuth` в зависимостях setTimeout-эффекта. После учащения `/auth/me` рендеры перезапускали/дублировали
  опрос `bot-login/status`, подтверждение терялось, и вход через бота не завершался. Перенесено на
  `useQuery` с `refetchInterval: 2000`, `onAuthRef`; `/auth/me` с 401 на экране входа больше не
  опрашивается, а после входа — каждые 5 секунд. После этого UI smoke прошёл.

### Alembic и данные

- Новая единственная ревизия `d4e5f6a7b8c9` (down_revision `c3d4e5f6a7b8`): удаляет назначения
  `procurement_responsible`, добавляет в `staff_invitations` четыре Telegram-поля и индекс.
  `alembic heads` — одна голова `d4e5f6a7b8c9`.
- На чистой локальной БД `office_r3_migrate`: upgrade → head, downgrade `c3d4e5f6a7b8`, повторный
  upgrade — успешно. UI-БД `office_ui_r3d` создана с нуля через upgrade head + bootstrap и успешно
  прошла весь UI smoke.
- Старые `.sh` не менялись: `backup_loop.sh`, `restore_backup_check.sh`, `docker-entrypoint.sh` —
  CRLF=False. `git diff --check` — exit 0 (поправлен лишний пустой EOF в `security.py`).

### Docker Compose: чистая БД и апгрейд с c3

- Изолированный **clean**-проект (ports 18080/18443, свой volume): `up -d --build` exit 0, все 7
  сервисов Up, api healthy, web `https://localhost:18443/api/health` 200, revision `d4...`, 4 новые
  колонки в `staff_invitations`, один bootstrap-пользователь.
- **Upgrade-копия текущих данных:** основной Docker-volume на момент проверки был на `c3d4e5f6a7b8`:
  35 уборок, 31 уведомление, 1 пользователь, 1 назначение `procurement_responsible`. Перед изменением
  снят полный дамп `backups/office-before-round3.dump` (95 948 байт). Дамп восстановлен в отдельный
  upgrade-volume (PostgreSQL 16, `pg_restore --clean --if-exists`) — до миграции c3 / 35 / 31 / 1 / 1.
  После `docker compose up -d --build` (новые образы) revision `d4...`, 35 уборок, 31 уведомление,
  1 пользователь, `procurement_responsible` = 0, `cleaning_responsible` = 1. Миграция данных прошла
  успешно. Первый запуск api после миграции упал на **тестовом** env: `INITIAL_ADMIN_TELEGRAM_ID`
  был 1000001 вместо реального Telegram ID администратора из дампа; bootstrap не создаёт второго
  человека с тем же именем. В изолированном `.tmp` env поставлен правильный ID — `up -d` поднял все
  сервисы, api healthy, `/api/health` 200. Это артефакт тестового env, а не кода/миграции; свежая
  БД и реальный `.env` проходят bootstrap без этого конфликта.
- **Основной volume:** после бэкапа выполнен `docker compose up -d --build` — revision `d4...`,
  35 уборок, 31 уведомление, 1 пользователь, procurement=0, cleaning=1 сохранены, api healthy, web
  `/api/health` 200; scheduler пишет `Telegram proxy enabled: http://ap-proxy:8080`.
- **Ограничение среды:** локальный SOCKS-upstream `host.docker.internal:10808`, через который
  `ap-proxy` ходит в Telegram, после рестарта Docker Desktop недоступен (connection refused), поэтому
  основной bot в этом финальном прогоне перезапускается с `ProxyError 503`. Это внешний прокси, не
  логика приложения; миграция/API/web/scheduler работают. В изолированных test-стеках Telegram-токен
  пустой намеренно, так что реальный polling в этом прогоне не подтверждён. В предыдущем раунде при
  работавшем SOCKS бот реально выходил в `Run polling`; код proxy и conflict-лога покрыт тестами.
- **Непроверенное в этом раунде:** реальная доставка сообщений Telegram при поднятом SOCKS, реальная
  запись Google Calendar, ручной визуальный просмотр на физическом телефоне/планшете (адаптив
  проверен CSS-классами и Playwright viewport 390×844).

## Раунд 4: разбор жалобы «иногда приглашение не действует»

### Что показали живые данные

- Скриншот пользователя «Приглашение больше не действует» был в 15:44 UTC. В логе основного
  `bot` за этот период — непрерывные `aiogram.dispatcher` ERROR
  `TelegramConflictError: Conflict: terminated by other getUpdates request; make sure that only one
  bot instance is running`, начиная с 14:56 UTC. Локально в этот момент был ровно один
  контейнер/один Python-процесс бота; `getWebhookInfo` показал `url` пустой (webhook не установлен).
  При остановленном нашем `bot` отдельный контрольный `getUpdates` сначала прошёл, а затем при
  повторной серии из 6 запросов `timeout=5` все 6 вернули `TelegramConflictError`. После остановки
  нашего bot, рестарта `ap-proxy` и повторного запуска bot в 16:09:02 UTC снова появился
  `Run polling`; за последующие несколько минут новых conflict/error строк в логе нет. Это
  доказывает перехват обновлений другим getUpdates-клиентом, а не ошибку адреса/токена/БД
  приглашения.
- В `staff_invitations` видно: один invite (id=2) успешно прошёл через наш bot (вероятно, в окно,
  когда он выигрывал getUpdates), а id=3–7 остались нетронутыми (`started_at NULL`) — их `/start`
  вообще не дошли до нашего процесса; ответы шли от другого poller-а. У executor-инвайтов также
  большинство осталось необработанными.
- Дополнительная проблема даже без конфликта: `/start` считался расходом ссылки. У сотрудника
  первый `/start` закреплял заявку за Telegram (другому сразу expired), у исполнителя при
  `started_at != NULL` любой повтор (даже тому же человеку) сразу возвращал expired. При
  потере/повторе сообщения человек видел «Приглашение больше не действует» и не мог попасть в
  регистрацию — повторные попытки иногда помогали только потому, что подключался другой poller.

### Исправления и проверка

- `staff_registration.handle_staff_start`: `/start` до ввода имени больше не расходует заявку;
  повтор тем же Telegram снова возвращает `STAFF_NAME_PROMPT`; незавершённую заявку может
  переоткрыть другой Telegram (привязка переходит по последнему Start), после чего текст старого
  Telegram уже не создаёт пользователя. `used_at` ставится только после успешного ввода имени.
- `executors.handle_executor_start`: то же для `exec_…` (повтор и takeover до `completed_at`);
  `completed_at`/использованная ссылка по-прежнему дают `MSG_INVITE_EXPIRED`. В
  `handle_executor_name_message` добавлена проверка `expires_at <= now` — после истечения 7 дней
  имя уже не регистрирует исполнителя. `handle_as_tasks=False` в основном `start_polling`
  означает последовательную обработку `/start` и следующего сообщения.
- `TelegramConflictLogFilter` на `aiogram.dispatcher`: внутренний бесконечный retry aiogram
  теперь сопровождается понятной строкой `app.bot`: «Бот с этим токеном уже запущен в другом
  месте. Остановите другой экземпляр бота или укажите другой TELEGRAM_BOT_TOKEN.» (не чаще раза в
  минуту). В живом логе 16:06 UTC эта строка появилась; прежний внешний try/except до реального
  исключения не доходил, что подтверждено исходником aiogram 3.34 `_listen_updates`.
- **63 passed** (`pytest tests -o addopts='' -q`, 53.66 с). Новые регрессии:
  `test_staff_start_can_retry_and_take_over_unfinished_invitation`,
  `test_executor_start_can_retry_take_over_and_expiry_is_checked_on_name`,
  `test_aiogram_conflict_filter_writes_clear_message`; обновлён старый тест
  `test_executor_registration_link_is_one_time_and_expires` (повторный Start до имени теперь
  снова просит имя, а после завершения — expired).
- Миграций в этом раунде не было (схема остаётся `d4e5f6a7b8c9`), `.sh` не менялись.
- Live-проверка: основной `docker compose up -d --build` выполнен с исправленным кодом
  (16:06 UTC); после описанного рестарта в 16:09:02 UTC основной bot пишет `Run polling` и не
  пишет `TelegramConflictError`/`Failed to fetch updates`; API healthy. Пользовательские
  invite-ссылки через Telegram-клиент из этой среды не нажимались — проверены unit/DB-flow
  (retry/takeover/expiry) и живое состояние polling.

## Раунд 5: повторный аудит по исходным PDF

### Backend

- Команда: `pytest tests -o addopts='' -q -p no:cacheprovider` с `TEST_DATABASE_URL` на отдельной базе
  `office_r5_pytest_test` (PostgreSQL 18.4, порт 55434).
- Итог: **63 passed, 1 deselected в 34.44 s**. Deselect — только
  `test_two_cleanings_same_date_get_two_separate_calendar_events`: он относится к Google Calendar,
  создаёт две уборки на дату через API и теперь противоречит PDF-ограничению. По условию задачи
  Google Calendar и связанные тесты не изменялись; полный прогон без deselect даёт 63 passed и
  ровно этот 1 failed (см. logs в `.tmp/pytest_r5_*.log`).
- Обновлены тесты: single-template/дата/напоминание (`test_new_requirements.py`), новый общий повтор
  (`test_repeat.py`), сообщения о занятой дате (`test_schedule.py`), агрегированный отчёт
  (`test_calendar_report.py`, `test_new_history_report_calendar.py`), требование обновления отчёта
  (`test_stage1_fixes.py`), возвращённая роль закупок (`test_auth_users.py`). Регрессии на
  одновременное создание (два параллельных запроса → 200+409), перенос на занятую дату, topup 00:05,
  смену дней, stop, отсутствие дублей и всеобщие напоминания добавлены/обновлены.
- `python -m compileall -q app` — exit 0; `alembic heads` — одна голова `e5f6a7b8c9d0`.

### Миграция

- Новая ревизия [`e5f6a7b8c9d0_restore_pdf_single_template_schedule.py`](../backend/alembic/versions/e5f6a7b8c9d0_restore_pdf_single_template_schedule.py)
  после `d4e5f6a7b8c9`.
- На чистой `office_r5_test`: `alembic upgrade head` exit 0 (все ревизии до e5).
- На полном клоне рабочей БД `office_r5_clone` (36 уборок, 3 пользователя, 35 уведомлений, 2 шаблона):
  `upgrade head` → `downgrade d4e5f6a7b8c9` → `upgrade head` exit 0. После миграции: 36 уборок
  сохранено, 1 шаблон «Основной» (2 зоны), 1 общая настройка напоминания, 31 cancelled / 3 completed /
  2 planned (13 старых future repeat-managed переведены в скрытые cancelled), повторы
  `is_active=false`, `repeat_active=false`, weekdays `[4,6]`, default executor id 1.
- Перед рабочей миграцией снят дамп `backups/office-before-round5-pdf.dump`; рабочая БД мигрирована
  при старте `api`: `alembic_version=e5f6a7b8c9d0`, те же контрольные количества.

### Frontend

- Восстановлены PDF-варианты SchedulePage (один повтор), ReminderSettingsPage (общий текст/время),
  ReportPage (агрегированные строки), TemplatePage (один шаблон); в CalendarPage добавлен блок
  «Ближайшая уборка», AddCleaningDialog больше не выбирает шаблон; People/Profile получили кнопки
  «Пригласить»/«Люди»; PageShell снова показывает «Назад».
- `npm run build` (сначала `tsc --noEmit`, затем `vite build`) — exit 0; 101 модуль, `dist/index.html`
  и ассеты собраны, предупреждений TypeScript нет. Первый запуск Vite в sandbox дал `spawn EPERM`
  для esbuild; повтор с доступом к дочернему процессу прошёл. Отдельный `tsc` в составе build — 0.

### Docker и живой стек

- `docker compose -f docker-compose.yml up -d --build` — exit 0; `api=healthy`, `db=healthy`,
  `bot`/`scheduler`/`web`/`ap-proxy`/`backup` — up; `curl -k https://127.0.0.1/` → 200,
  `/api/health` → `{"status":"ok"}`; scheduler после миграции пишет `repeat_created: 0` без ошибок.
- **Остаётся внешняя проблема Telegram:** после пересборки в 10:56 UTC основной bot снова получил
  `TelegramConflictError` (тот же токен опрашивает другой getUpdates-клиент); остановка bot →
  restart ap-proxy → start bot дала `Run polling` в 10:56:52 UTC, но через ~5 секунд conflict
  вернулся. Локально один контейнер bot. Код и тесты раунда 5 здесь ни при чём; это не регрессия
  миграции. Нужно остановить другой экземпляр/машину с этим токеном или перевыпустить токен у
  `@BotFather`; до этого сообщения сотрудникам могут приходить не в наш процесс. Google Calendar
  и его конфигурация не менялись.
- Реальный UI-прогон в браузере после замены страниц не повторялся; проверены production-сборка,
  API/логи Docker, типы и backend-тесты. Существующие live-данные после миграции сохранены
  (36 уборок), но инвайты/уведомления конкретным людям в этом раунде вручную не отправлялись.
