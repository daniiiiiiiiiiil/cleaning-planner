export interface Me {
  id: number
  full_name: string
  telegram_username?: string | null
  is_enabled: boolean
  is_system_admin: boolean
  bot_connected: boolean
  roles: string[]
  role_labels: string[]
  is_cleaning_responsible: boolean
  has_any_special?: boolean
  version: number
}

export type CleaningStatus = 'planned' | 'in_progress' | 'completed' | 'not_done' | 'cancelled'
export type DayColor = 'green' | 'yellow' | 'red' | 'blue' | 'grey'

export interface ExecutorBrief {
  id: number
  name: string
  is_revoked: boolean
}

export interface CleaningSummary {
  id: number
  date: string
  date_label: string
  status: CleaningStatus
  status_label: string
  color: DayColor
  executor: ExecutorBrief | null
  executor_unassigned: boolean
  executor_overridden: boolean
  origin: string
  repeat_managed: boolean
  hidden_from_schedule: boolean
  calendar_state: string
  calendar_label: string
  reminder_failed_count: number
  reminder_failed_text: string | null
  executor_notification_failed: boolean
  executor_notification_failed_text: string | null
  items_total: number
  items_done: number
  has_missing: boolean
  is_today: boolean
  version: number
  completion_type: 'manual' | 'auto' | null
  completed_label: string | null
  checklist_created_at: string | null
}

export interface CleaningItem {
  id: number
  zone_name: string
  item_name: string
  item_position: number
  is_checked: boolean
  checked_by_name: string | null
  checked_at: string | null
  checked_label: string | null
  comment: string | null
  comment_by_name: string | null
  corrected_label: string | null
  version: number
}

export interface CleaningZone {
  name: string
  items: CleaningItem[]
}

export interface CleaningDetail extends CleaningSummary {
  items: CleaningItem[]
  zones: CleaningZone[]
  can_edit: boolean
  can_complete: boolean
  can_correct: boolean
  counts: { done: number; total: number }
  state?: string
  message?: string
}

export interface Dashboard {
  today: string
  today_label: string
  nearest: CleaningSummary | null
  today_cleaning: CleaningSummary | null
  server_now: string
}

export interface TemplateItem {
  id: number
  name: string
  position: number
  zone_id: number
}

export interface TemplateZone {
  id: number
  name: string
  position: number
  items: TemplateItem[]
}

export interface TemplateResponse {
  version: number
  zones: TemplateZone[]
  total_items: number
  is_empty: boolean
}

export interface ReminderSettings {
  text: string
  custom_text: string | null
  default_text: string
  time: string
  version: number
}

export interface RepeatSettings {
  active: boolean
  weekdays: number[]
  default_executor_id: number | null
  default_executor: ExecutorBrief | null
  version: number
  horizon_days: number
}

export interface ScheduleOverview {
  today: string
  repeat: RepeatSettings
  reminder: ReminderSettings
  cleanings: CleaningSummary[]
  server_now: string
}

export interface Executor {
  id: number
  name: string
  is_revoked: boolean
  telegram_connected: boolean
  version: number
  created_at?: string | null
  links_sent?: number
}

export interface ExecutorsResponse {
  items: Executor[]
}

export interface ExecutorInviteResponse {
  url: string
  expires_at: string
  ttl_days: number
}

export interface ReportRow {
  zone_name: string
  item_name: string
  missed_count: number
  total_count: number
  percent: number
  text: string
}

export interface Report {
  start: string
  end: string
  days: number
  completed: number
  not_done: number
  cancelled: number
  rows: ReportRow[]
}

export interface StaffUser {
  id: number
  full_name: string
  is_enabled: boolean
  is_system_admin: boolean
  bot_connected: boolean
  roles: string[]
  role_labels: string[]
  version: number
  created_at?: string | null
}

export interface RoleInfo {
  code: string
  label: string
  holders_count: number
  has_holder: boolean
  can_toggle: boolean
  can_assign_first: boolean
}

export interface UsersResponse {
  users: StaffUser[]
  roles: RoleInfo[]
  viewer_can_manage: boolean
}

export interface SystemStatus {
  server_time: string
  users_total: number
  users_enabled: number
  executors_total: number
  executors_active: number
  cleanings: Record<string, number>
  notifications: Record<string, number>
  calendar_unsynced: number
  services: { name: string; last_seen_at: string | null; details: Record<string, unknown> | null }[]
}

export interface PublicConfig {
  app_name: string
  telegram_bot_username: string
  telegram_bot_id: number | null
  company_timezone: string
  telegram_auth_max_age_seconds: number
}

export type TelegramAuthResult =
  | { status: 'authenticated'; user: Me }
  | { status: 'registration_required'; registration_token: string }

export interface TelegramLoginLinkResponse {
  status: 'pending'
  token: string
  url: string
  tg_url: string
  bot_username: string
  expires_at: string
  expires_in_seconds: number
  poll_interval_ms: number
}

export type TelegramLoginPollResponse =
  | { status: 'pending'; expires_at: string }
  | { status: 'authenticated'; user: Me }
  | { status: 'registration_required'; registration_token: string }

export interface LinkMessageResponse {
  state: string
  message?: string
}
