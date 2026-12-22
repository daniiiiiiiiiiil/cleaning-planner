import { useQuery } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import type { SystemStatus } from '../lib/types'
import { ErrorCard, PageShell, Spinner } from '../components/ui'

const LABELS: Record<string, string> = {
  planned: 'Запланировано',
  in_progress: 'Идёт',
  completed: 'Завершено',
  not_done: 'Не проведено',
  cancelled: 'Отменено',
  pending: 'Ожидают отправки',
  sent: 'Отправлено',
  failed: 'Не доставлено',
}

function formatMoment(iso: string | null): string {
  if (!iso) return 'нет данных'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return date.toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function SystemStatusPage() {
  const statusQuery = useQuery<SystemStatus>({
    queryKey: ['system-status'],
    queryFn: () => api<SystemStatus>('/system/status'),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })

  if (statusQuery.isLoading) {
    return (
      <PageShell title="Состояние системы" backFallback="/profile">
        <Spinner />
      </PageShell>
    )
  }
  if (statusQuery.isError || !statusQuery.data) {
    return (
      <PageShell title="Состояние системы" backFallback="/profile">
        <ErrorCard
          text={
            statusQuery.error instanceof ApiError
              ? statusQuery.error.message
              : 'Не удалось получить состояние системы.'
          }
        />
      </PageShell>
    )
  }
  const status = statusQuery.data
  return (
    <PageShell
      title="Состояние системы"
      backFallback="/profile"
      subtitle="Технический обзор для SYSTEM_ADMIN. Данные обновляются каждые 5 секунд."
    >
      <div className="grid grid-cols-2 gap-3">
        <Metric label="Сотрудники" value={`${status.users_enabled} / ${status.users_total}`} hint="активны / всего" />
        <Metric label="Исполнители" value={`${status.executors_active} / ${status.executors_total}`} hint="активны / всего" />
        <Metric label="Уборок без календаря" value={String(status.calendar_unsynced)} hint="Не синхронизировано" />
        <Metric
          label="Уведомления в очереди"
          value={String(status.notifications.pending ?? 0)}
          hint={`не доставлено: ${status.notifications.failed ?? 0}`}
        />
      </div>

      <section className="card mt-4 p-4">
        <h2 className="text-sm font-bold uppercase tracking-wide text-slate-500">Уборки</h2>
        <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
          {Object.entries(status.cleanings).length === 0 && <p className="text-slate-400">Нет записей</p>}
          {Object.entries(status.cleanings).map(([statusKey, count]) => (
            <div key={statusKey} className="flex items-center justify-between gap-2">
              <dt className="text-slate-600">{LABELS[statusKey] ?? statusKey}</dt>
              <dd className="font-semibold text-slate-900">{count}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="card mt-4 p-4">
        <h2 className="text-sm font-bold uppercase tracking-wide text-slate-500">Уведомления</h2>
        <dl className="mt-3 grid gap-2 text-sm">
          {Object.entries(status.notifications).length === 0 && <p className="text-slate-400">Нет записей</p>}
          {Object.entries(status.notifications).map(([statusKey, count]) => (
            <div key={statusKey} className="flex items-center justify-between gap-2">
              <dt className="text-slate-600">{LABELS[statusKey] ?? statusKey}</dt>
              <dd className="font-semibold text-slate-900">{count}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="card mt-4 p-4">
        <h2 className="text-sm font-bold uppercase tracking-wide text-slate-500">Процессы</h2>
        {status.services.length === 0 && <p className="mt-3 text-sm text-slate-400">Пульс процессов ещё не получен.</p>}
        <ul className="mt-3 space-y-2">
          {status.services.map((service) => (
            <li key={service.name} className="flex items-center justify-between gap-3 rounded-xl bg-slate-50 px-3 py-2.5 text-sm">
              <span className="font-medium text-slate-700">{service.name}</span>
              <span className="text-right text-xs text-slate-500">{formatMoment(service.last_seen_at)}</span>
            </li>
          ))}
        </ul>
        <p className="mt-3 text-xs text-slate-500">Время сервера: {formatMoment(status.server_time)}</p>
      </section>
    </PageShell>
  )
}

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="card p-4">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-extrabold text-slate-900">{value}</p>
      {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
    </div>
  )
}
