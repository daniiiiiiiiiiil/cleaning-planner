import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import { dayMonthFromIso } from '../lib/dates'
import type { CleaningDetail, CleaningSummary, DayColor } from '../lib/types'
import { CleaningView } from '../components/CleaningView'
import { ErrorCard, PageShell, Spinner, StatusChip } from '../components/ui'

interface DayOverview {
  date: string
  date_label: string
  color: DayColor
  cleanings: CleaningSummary[]
}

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

function OfflineNotice() {
  return (
    <div
      role="alert"
      className="mb-3 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm font-medium text-amber-900"
    >
      Нет связи, изменение не сохранено
    </div>
  )
}

export function CleaningPage() {
  const params = useParams()
  const id = params.id ?? ''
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
      <PageShell title="Чек-лист" backFallback="/">
        <Spinner />
      </PageShell>
    )
  }
  if (!detailQuery.data) {
    return (
      <PageShell title="Чек-лист" backFallback="/">
        <ErrorCard
          text={
            detailQuery.error instanceof ApiError
              ? detailQuery.error.message
              : 'Не удалось загрузить чек-лист.'
          }
        />
      </PageShell>
    )
  }
  const detail = detailQuery.data
  return (
    <PageShell title="Чек-лист" backFallback="/">
      {detailQuery.isError && <OfflineNotice />}
      <CleaningView detail={detail} mode="staff" queryKey={queryKey} />
    </PageShell>
  )
}

export function HistoryDetailPage() {
  const params = useParams()
  const date = params.date ?? ''
  const valid = /^\d{4}-\d{2}-\d{2}$/.test(date)
  const queryKey = ['day', date]
  const dayQuery = useQuery<DayOverview>({
    queryKey,
    queryFn: () => api<DayOverview>(`/days/${date}`),
    enabled: valid,
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })

  const title = valid ? dayMonthFromIso(date) : 'Чек-лист'
  if (!valid) {
    return (
      <PageShell title="Чек-лист" backFallback="/history">
        <ErrorCard text="В этот день уборки нет." />
      </PageShell>
    )
  }
  if (dayQuery.isLoading && !dayQuery.data) {
    return (
      <PageShell title={title} backFallback="/history">
        <Spinner />
      </PageShell>
    )
  }
  if (!dayQuery.data) {
    const message =
      dayQuery.error instanceof ApiError ? dayQuery.error.message : 'Не удалось загрузить уборки этого дня.'
    return (
      <PageShell title={title} backFallback="/history">
        <ErrorCard text={message} />
      </PageShell>
    )
  }
  const day = dayQuery.data
  return (
    <PageShell title={title} backFallback="/history">
      {dayQuery.isError && <OfflineNotice />}
      <p className="mb-3 text-sm text-slate-500">
        Уборок в этот день: {day.cleanings.length}. Нажмите на нужную, чтобы открыть чек-лист.
      </p>
      <div className="space-y-3">
        {day.cleanings.map((cleaning) => (
          <article key={cleaning.id} className="card p-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-lg font-bold text-slate-900">
                  {cleaning.start_time} · {cleaning.place}
                </p>
                <p className="mt-1 text-sm font-medium text-slate-700">
                  {cleaning.template_name ?? 'Уборка офиса'}
                </p>
                <p className="mt-1 text-sm text-slate-500">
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
            <Link to={`/cleaning/${cleaning.id}`} className="btn-primary btn-sm mt-3 w-full">
              Открыть чек-лист
            </Link>
          </article>
        ))}
      </div>
    </PageShell>
  )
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
        <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-700 text-base font-black text-white">
          О
        </div>
        <div>
          <p className="text-sm font-bold leading-tight text-slate-900">Офис-бот</p>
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
