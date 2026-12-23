import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import { dayMonthFromIso } from '../lib/dates'
import { useDashboardQuery } from '../lib/queries'
import type { CleaningDetail, CleaningSummary } from '../lib/types'
import { CleaningView } from '../components/CleaningView'
import { ErrorCard, PageShell, Spinner, StatusChip } from '../components/ui'

function FullScreenSpinner({ label }: { label?: string }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-paper">
      <Spinner label={label} />
    </div>
  )
}

function CenteredMessage({ message }: { message: string }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-paper px-6">
      <p className="max-w-sm text-center text-xl font-semibold leading-snug text-slate-800" role="alert">
        {message}
      </p>
    </div>
  )
}

export function OfflineNotice() {
  return (
    <div
      role="alert"
      className="mb-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm font-medium text-amber-900"
    >
      Нет связи, изменение не сохранено
    </div>
  )
}

function ChecklistCard({ cleaning }: { cleaning: CleaningSummary }) {
  return (
    <article className="card p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-lg font-semibold tracking-[-0.02em] text-ink">
            {cleaning.start_time} · {cleaning.place}
          </p>
          <p className="mt-1 text-sm text-slate-600">{cleaning.template_name ?? 'Уборка офиса'}</p>
          <p className="mt-0.5 text-xs text-slate-500">
            {cleaning.executor ? cleaning.executor.name : 'Исполнитель не назначен'}
          </p>
        </div>
        <StatusChip status={cleaning.status} label={cleaning.status_label} />
      </div>
      {cleaning.items_total > 0 && (
        <p className="mt-2 text-xs text-slate-500">
          Выполнено {cleaning.items_done} из {cleaning.items_total}
        </p>
      )}
      <Link to={`/checklist/${cleaning.id}`} className="btn-primary btn-sm mt-3 w-full">
        Открыть чек-лист
      </Link>
    </article>
  )
}

function ChecklistToday() {
  const dashboard = useDashboardQuery()
  const cleanings = dashboard.data?.today_cleanings ?? []

  if (dashboard.isLoading) {
    return (
      <PageShell title="Чек-лист">
        <Spinner label="Загружаем чек-листы…" />
      </PageShell>
    )
  }
  if (dashboard.isError) {
    return (
      <PageShell title="Чек-лист">
        <ErrorCard
          text={dashboard.error instanceof ApiError ? dashboard.error.message : 'Не удалось загрузить чек-листы.'}
        />
      </PageShell>
    )
  }
  return (
    <PageShell
      title="Чек-лист"
      subtitle={dashboard.data?.today ? `Сегодня, ${dashboard.data.today_label}. Выберите уборку или откройте её день в календаре.` : undefined}
      right={
        <Link to="/calendar" className="btn-secondary btn-sm">
          К календарю
        </Link>
      }
    >
      {cleanings.length === 0 ? (
        <div className="card p-6">
          <p className="text-base font-semibold text-ink">Сегодня уборок нет</p>
          <p className="mt-1.5 text-sm leading-relaxed text-slate-500">
            Выберите день в календаре — чек-лист откроется из панели дня.
          </p>
          <Link to="/calendar" className="btn-secondary mt-4 w-full sm:w-auto">
            Открыть календарь
          </Link>
        </div>
      ) : (
        <div className="space-y-3">
          {cleanings.map((cleaning) => (
            <ChecklistCard key={cleaning.id} cleaning={cleaning} />
          ))}
        </div>
      )}
    </PageShell>
  )
}

function ChecklistDetail({ id }: { id: string }) {
  const queryKey = ['cleaning', id]
  const detailQuery = useQuery<CleaningDetail>({
    queryKey,
    queryFn: () => api<CleaningDetail>(`/cleanings/${id}`),
    enabled: Boolean(id),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })

  if (detailQuery.isLoading && !detailQuery.data) {
    return (
      <PageShell title="Чек-лист">
        <Spinner />
      </PageShell>
    )
  }
  if (!detailQuery.data) {
    return (
      <PageShell title="Чек-лист" right={<Link to="/calendar" className="btn-secondary btn-sm">К календарю</Link>}>
        <ErrorCard
          text={detailQuery.error instanceof ApiError ? detailQuery.error.message : 'Не удалось загрузить чек-лист.'}
        />
      </PageShell>
    )
  }
  return (
    <PageShell title="Чек-лист" right={<Link to="/calendar" className="btn-secondary btn-sm">К календарю</Link>}>
      {detailQuery.isError && <OfflineNotice />}
      <CleaningView detail={detailQuery.data} mode="staff" queryKey={queryKey} />
    </PageShell>
  )
}

export function ChecklistPage() {
  const params = useParams()
  return params.id ? <ChecklistDetail id={params.id} /> : <ChecklistToday />
}

export function ExecutorLinkPage() {
  const params = useParams()
  const token = params.token ?? ''
  const queryKey = ['executor-link', token]
  const linkQuery = useQuery<CleaningDetail | { state: string; message?: string }>({
    queryKey,
    queryFn: () => api(`/public/executor-link/${encodeURIComponent(token)}`),
    enabled: Boolean(token),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
    retry: 1,
  })

  if (linkQuery.isLoading && !linkQuery.data) return <FullScreenSpinner label="Загружаем чек-лист…" />
  if (!linkQuery.data) {
    return (
      <CenteredMessage
        message={
          linkQuery.error instanceof ApiError
            ? linkQuery.error.message
            : 'Не удалось открыть ссылку. Попробуйте ещё раз.'
        }
      />
    )
  }
  const data = linkQuery.data
  if (!('items' in data)) {
    return <CenteredMessage message={data.message ?? ''} />
  }
  return (
    <div className="container-app safe-bottom pt-6">
      {linkQuery.isError && <OfflineNotice />}
      <div className="mb-4 flex items-center gap-2.5">
        <div className="flex h-9 w-9 items-center justify-center rounded-full bg-ink text-base font-semibold text-white">
          О
        </div>
        <div>
          <p className="text-sm font-semibold leading-tight text-ink">Офис-бот</p>
          <p className="text-[11px] text-slate-500">Уборка офиса</p>
        </div>
      </div>
      <CleaningView detail={data} mode="link" token={token} queryKey={queryKey} />
      <p className="mt-6 text-center text-xs leading-relaxed text-slate-400">
        Персональная ссылка исполнителя. Она открывает чек-лист только в день этой уборки.
      </p>
    </div>
  )
}
