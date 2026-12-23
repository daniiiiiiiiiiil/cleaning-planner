import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import { addDaysIso, fullDateFromIso, pluralRu } from '../lib/dates'
import { useDashboardQuery } from '../lib/queries'
import type { Report } from '../lib/types'
import { ErrorCard, PageShell, Spinner } from '../components/ui'

export function ReportPage() {
  const dashboard = useDashboardQuery()
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')

  useEffect(() => {
    if (dashboard.data?.today && !start && !end) {
      setEnd(dashboard.data.today)
      setStart(addDaysIso(dashboard.data.today, -29))
    }
  }, [dashboard.data?.today, start, end])

  const reportQuery = useQuery<Report>({
    queryKey: ['report', start, end],
    queryFn: () => api<Report>(`/report?start=${start}&end=${end}`),
    enabled: Boolean(start && end),
    retry: false,
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })
  const report = reportQuery.data

  return (
    <PageShell
      title="Отчёт"
      backFallback="/history"
      subtitle="Пропущенные пункты за период — каждая уборка учитывается отдельно. По умолчанию — последние 30 дней, включая сегодняшний."
    >
      <section className="card p-4">
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="label" htmlFor="report-start">
              С
            </label>
            <input
              id="report-start"
              type="date"
              className="input"
              value={start}
              max={end || undefined}
              onChange={(event) => setStart(event.target.value)}
            />
          </div>
          <div>
            <label className="label" htmlFor="report-end">
              По
            </label>
            <input
              id="report-end"
              type="date"
              className="input"
              value={end}
              min={start || undefined}
              onChange={(event) => setEnd(event.target.value)}
            />
          </div>
        </div>
        {start && end && (
          <p className="mt-3 text-xs leading-relaxed text-slate-500">
            {fullDateFromIso(start)} — {fullDateFromIso(end)}
            {report && ` · ${report.days} ${pluralRu(report.days, 'день', 'дня', 'дней')}`}
          </p>
        )}
      </section>

      {reportQuery.isLoading && (
        <div className="card mt-4">
          <Spinner />
        </div>
      )}
      {reportQuery.isError && (
        <div className="mt-4">
          <ErrorCard
            text={reportQuery.error instanceof ApiError ? reportQuery.error.message : 'Не удалось построить отчёт.'}
          />
        </div>
      )}

      {report && !reportQuery.isError && (
        <>
          <div className="mt-4 grid grid-cols-3 gap-2.5">
            <div className="card p-3 text-center">
              <p className="text-2xl font-extrabold text-emerald-700">{report.completed}</p>
              <p className="mt-1 text-[11px] font-medium leading-tight text-slate-500">завершено</p>
            </div>
            <div className="card p-3 text-center">
              <p className="text-2xl font-extrabold text-rose-600">{report.not_done}</p>
              <p className="mt-1 text-[11px] font-medium leading-tight text-slate-500">не проведено</p>
            </div>
            <div className="card p-3 text-center">
              <p className="text-2xl font-extrabold text-slate-600">{report.cancelled}</p>
              <p className="mt-1 text-[11px] font-medium leading-tight text-slate-500">отменено</p>
            </div>
          </div>

          <div className="mb-3 mt-6 flex items-end justify-between gap-2">
            <h2 className="section-title">Пропущенные пункты по уборкам</h2>
            <span className="text-[11px] text-slate-500">по убыванию доли</span>
          </div>

          {report.rows.length === 0 ? (
            <div className="card p-5 text-center text-sm leading-relaxed text-slate-500">
              За выбранный период завершённых уборок с пропущенными пунктами нет.
            </div>
          ) : (
            <div className="space-y-3">
              {report.rows.map((row) => {
                const high = row.percent >= 50
                return (
                  <article key={row.cleaning_id} className="card p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <p className="text-xs font-medium text-slate-500">
                          {row.date_label}, {row.start_time} · {row.place}
                        </p>
                        <p className="mt-0.5 break-words text-[15px] font-bold leading-snug text-slate-900">
                          {row.template_name ?? 'Уборка офиса'}
                        </p>
                        <p className="mt-0.5 text-xs text-slate-500">
                          {row.executor_name ?? 'Исполнитель не назначен'}
                        </p>
                      </div>
                      <p className={'shrink-0 text-2xl font-extrabold ' + (high ? 'text-rose-600' : 'text-amber-600')}>
                        {row.percent} %
                      </p>
                    </div>
                    <ul className="mt-3 space-y-1 text-sm text-slate-700">
                      {row.missed_items.map((item, index) => (
                        <li key={`${item.zone_name}:${item.item_name}:${index}`} className="break-words">
                          <span className="text-slate-500">{item.zone_name} · </span>
                          {item.item_name}
                        </li>
                      ))}
                    </ul>
                    <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-slate-100">
                      <div
                        className={'h-full rounded-full ' + (high ? 'bg-rose-500' : 'bg-amber-400')}
                        style={{ width: `${Math.min(row.percent, 100)}%` }}
                      />
                    </div>
                    <div className="mt-2 flex items-center justify-between text-xs text-slate-500">
                      <span>
                        Пропущено: {row.missed_count} из {row.total_count}
                      </span>
                      <span>{row.percent} % пунктов уборки</span>
                    </div>
                  </article>
                )
              })}
            </div>
          )}
        </>
      )}
    </PageShell>
  )
}
