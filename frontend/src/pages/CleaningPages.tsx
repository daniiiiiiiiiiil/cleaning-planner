import { useQuery } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import { dayMonthFromIso } from '../lib/dates'
import type { CleaningDetail } from '../lib/types'
import { CleaningView } from '../components/CleaningView'
import { ErrorCard, PageShell, Spinner } from '../components/ui'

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

  if (detailQuery.isLoading) {
    return (
      <PageShell title="Чек-лист" backFallback="/">
        <Spinner />
      </PageShell>
    )
  }
  if (detailQuery.isError || !detailQuery.data) {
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
      <CleaningView detail={detail} mode="staff" queryKey={queryKey} />
    </PageShell>
  )
}

export function HistoryDetailPage() {
  const params = useParams()
  const date = params.date ?? ''
  const valid = /^\d{4}-\d{2}-\d{2}$/.test(date)
  const queryKey = ['day', date]
  const detailQuery = useQuery<CleaningDetail>({
    queryKey,
    queryFn: () => api<CleaningDetail>(`/days/${date}`),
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
  if (detailQuery.isLoading) {
    return (
      <PageShell title={title} backFallback="/history">
        <Spinner />
      </PageShell>
    )
  }
  if (detailQuery.isError || !detailQuery.data) {
    const message =
      detailQuery.error instanceof ApiError ? detailQuery.error.message : 'Не удалось загрузить чек-лист.'
    return (
      <PageShell title={title} backFallback="/history">
        <ErrorCard text={message} />
      </PageShell>
    )
  }
  return (
    <PageShell title={title} backFallback="/history">
      <CleaningView detail={detailQuery.data} mode="staff" queryKey={queryKey} />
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

  if (linkQuery.isLoading) return <FullScreenSpinner label="Загружаем чек-лист…" />
  if (linkQuery.isError || !linkQuery.data) {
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
