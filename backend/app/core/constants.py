from __future__ import annotations

# Особые роли (одна на систему; в этом продукте реализована уборка).
ROLE_CLEANING = "cleaning_responsible"
ROLE_PROCUREMENT = "procurement_responsible"
ROLE_ACCOUNTING = "accounting_admin"
SPECIAL_ROLES: tuple[str, ...] = (ROLE_PROCUREMENT, ROLE_CLEANING, ROLE_ACCOUNTING)
ROLE_LABELS: dict[str, str] = {
    ROLE_PROCUREMENT: "Ответственный за закупки",
    ROLE_CLEANING: "Ответственный за уборку",
    ROLE_ACCOUNTING: "Администратор учёта",
}

# Статусы уборки.
STATUS_PLANNED = "planned"
STATUS_IN_PROGRESS = "in_progress"
STATUS_COMPLETED = "completed"
STATUS_NOT_DONE = "not_done"
STATUS_CANCELLED = "cancelled"
CLEANING_STATUSES: tuple[str, ...] = (
    STATUS_PLANNED,
    STATUS_IN_PROGRESS,
    STATUS_COMPLETED,
    STATUS_NOT_DONE,
    STATUS_CANCELLED,
)
STATUS_LABELS: dict[str, str] = {
    STATUS_PLANNED: "Запланирована",
    STATUS_IN_PROGRESS: "Идёт",
    STATUS_COMPLETED: "Завершена",
    STATUS_NOT_DONE: "Не проведена",
    STATUS_CANCELLED: "Отменена",
}

DEFAULT_REMINDER_TEXT = "Уберите посуду со столов и личные вещи с пола"
REMINDER_FIELD = "Текст напоминания"
DEFAULT_REMINDER_TIME = "16:00"

# Тексты, закреплённые в ТЗ дословно.
MSG_INVITE_EXPIRED = "Приглашение больше не действует. Попросите новое"
MSG_ACCESS_ONLY_STAFF = "Доступ только для сотрудников офиса"
MSG_LINK_REVOKED = "Ссылка больше не действует. Обратитесь к ответственному"
MSG_NOTHING_TODAY = "Сегодня уборки нет."
MSG_CANCELLED_TODAY = "Уборка на сегодня отменена"
MSG_OFFLINE = "Нет связи, изменение не сохранено"
MSG_CONFLICT = "Данные уже изменили. Показано текущее состояние"
MSG_DATE_BUSY = "На эту дату уборка уже запланирована"
MSG_EMPTY_TEMPLATE = "Сначала добавьте в шаблон хотя бы один пункт"
MSG_LAST_ROLE = "Сначала назначьте другого человека на эту роль"
MSG_NAME_EXISTS = "Имя: такой человек уже есть, добавьте отчество"
MSG_AUTO_CLOSED = "Уборка закрыта автоматически в конце дня"

# Ключи календарных отметок дня в истории.
COLOR_GREEN = "green"
COLOR_YELLOW = "yellow"
COLOR_RED = "red"
COLOR_BLUE = "blue"
COLOR_GREY = "grey"

# Типы уведомлений (outbox).
KIND_STAFF_REMINDER = "staff_reminder"
KIND_STAFF_CANCEL = "staff_cancel"
KIND_STAFF_MOVE = "staff_move"
KIND_EXECUTOR_ASSIGN_DATE = "executor_assign_date"
KIND_EXECUTOR_WEEKDAYS = "executor_weekdays"
KIND_EXECUTOR_TASK_LINK = "executor_task_link"
KIND_EXECUTOR_MOVE = "executor_move"
KIND_EXECUTOR_CANCEL = "executor_cancel"
KIND_EXECUTOR_REPLACED = "executor_replaced"
KIND_EXECUTOR_REISSUE = "executor_reissue"

EXECUTOR_INVITE_PREFIX = "exec_"
BOT_CONNECT_PREFIX = "connect_"
LOGIN_LINK_PREFIX = "login_"

# Deep-link вход через бота (одноразовая ссылка).
LOGIN_STATUS_PENDING = "pending"
LOGIN_STATUS_CONFIRMED = "confirmed"
LOGIN_STATUS_CONSUMED = "consumed"
LOGIN_STATUS_CANCELLED = "cancelled"
LOGIN_STATUS_EXPIRED = "expired"
LOGIN_STATUS_DENIED = "denied"

MSG_LOGIN_CONFIRMED = "Вход подтверждён. Вернитесь на сайт — страница обновится автоматически."
MSG_LOGIN_LINK_INVALID = "Ссылка для входа недействительна. Получите новую на сайте."
MSG_LOGIN_LINK_USED = "Ссылка для входа уже использована. Получите новую на сайте."
MSG_LOGIN_LINK_EXPIRED = "Ссылка для входа истекла. Получите новую на сайте."
MSG_LOGIN_LINK_CANCELLED = "Ссылка для входа отменена. Получите новую на сайте."
MSG_TELEGRAM_LOGIN_NOT_CONFIGURED = "Вход через Telegram не настроен."
