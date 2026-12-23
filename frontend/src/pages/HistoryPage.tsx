import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import {
  MONTHS_NOMINATIVE,
  WEEKDAYS_SHORT,
  daysInMonth,
  firstWeekdayOffset,
  isoFromParts,
  monthEndIso,
  monthStartIso,
  monthTitle,
  parseIso,
} from '../lib/dates'
import { useDashboardQuery, useMeQuery } from '../lib/queries'
import type { CleaningSummary, DayColor } from '../lib/types'
import { ErrorCard, PageShell, Spinner } from '../components/ui'
import { ChevronLeftIcon, ChevronRightIcon } from '../components/Icons'

export const DAY_STYLE: Record<
  DayColor,
  { circle: string; badge: string; symbol: string; label: string; legend: string }
> = {
  green: {
    circle: 'bg-emerald-600 text-white',
    badge: 'border-emerald-600 text-emerald-700',
    symbol: '✓',
    label: 'все пункты выполнены',
    legend: 'bg-emerald-600 text-white',
  },
  yellow: {
    circle: 'bg-amber-400 text-slate-900',
    badge: 'border-amber-500 text-amber-700',
    symbol: '!',
    label: 'есть пропущенные пункты',
    legend: 'bg-amber-400 text-slate-900',
  },
  red: {
    circle: 'bg-rose-600 text-white',
    badge: 'border-rose-600 text-rose-700',
    symbol: '✕',
    label: 'есть непроведённая',
    legend: 'bg-rose-600 text-white',
  },
  blue: {
    circle: 'bg-sky-600 text-white',
    badge: 'border-sky-600 text-sky-700',
    symbol: '●',
    label: 'есть незавершённая',
    legend: 'bg-sky-600 text-white',
  },
  grey: {
    circle: 'bg-slate-200 text-slate-500',
    badge: 'border-slate-400 text-slate-500',
    symbol: '–',
    label: 'все отменены',
    legend: 'bg-slate-200 text-slate-500',
  },
}

interface MonthResponse {
  start: string
  end: string
  items: CleaningSummary[]
  days: { date: string; color: DayColor; count: number; cleanings: CleaningSummary[] }[]
}

export function HistoryPage() {
  const meQuery = useMeQuery()
  const dashboard = useDashboardQuery()
  const [anchor, setAnchor] = useState<{ year: number; month: number } | null>(null)
  const [today, setToday] = useState<string | null>(null)

  useEffect(() => {
    if (dashboard.data?.today && !anchor) {
      const parsed = parseIso(dashboard.data.today)
      setAnchor({ year: parsed.year, month: parsed.month })
      setToday(dashboard.data.today)
    }
  }, [dashboard.data?.today, anchor])

  const start = anchor ? monthStartIso(anchor.year, anchor.month) : null
  const end = anchor ? monthEndIso(anchor.year, anchor.month) : null
  const monthQuery = useQuery<MonthResponse>({
    queryKey: ['history', anchor?.year, anchor?.month],
    queryFn: () => api<MonthResponse>(`/cleanings?start=${start}&end=${end}`),
    enabled: anchor !== null,
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })

  const byDate = useMemo(() => {
    const map = new Map<string, { date: string; color: DayColor; count: number; cleanings: CleaningSummary[] }>()
    for (const item of monthQuery.data?.days ?? []) map.set(item.date, item)
    return map
  }, [monthQuery.data])

  const responsible = meQuery.data?.is_cleaning_responsible === true

  if (!anchor) {
    return (
      <PageShell title="История" backFallback="/">
        <Spinner />
      </PageShell>
    )
  }

  const totalDays = daysInMonth(anchor.year, anchor.month)
  const offset = firstWeekdayOffset(anchor.year, anchor.month)
  const cells: (number | null)[] = [
    ...Array.from({ length: offset }, () => null),
    ...Array.from({ length: totalDays }, (_, index) => index + 1),
  ]
  while (cells.length % 7 !== 0) cells.push(null)

  function shiftMonth(delta: number) {
    setAnchor((current) => {
      if (!current) return current
      const next = new Date(Date.UTC(current.year, current.month + delta, 1))
      return { year: next.getUTCFullYear(), month: next.getUTCMonth() }
    })
  }

  function goToday() {
    if (!today) return
    const parsed = parseIso(today)
    setAnchor({ year: parsed.year, month: parsed.month })
  }

  return (
    <PageShell
      title="История"
      backFallback="/"
      subtitle="Нажмите на день с уборкой, чтобы открыть список уборок этого дня."
      right={
        responsible ? (
          <Link to="/report" className="btn-primary btn-sm">
            Отчёт
          </Link>
        ) : undefined
      }
    >
      <section className="card p-4">
        <div className="flex items-center justify-between gap-2">
          <button type="button" className="icon-btn" aria-label="Предыдущий месяц" onClick={() => shiftMonth(-1)}>
            <ChevronLeftIcon className="h-4 w-4" />
          </button>
          <div className="text-center">
            <h2 className="text-lg font-bold text-slate-900">{monthTitle(anchor.year, anchor.month)}</h2>
            {today && (
              <button type="button" className="text-xs font-medium text-brand-700" onClick={goToday}>
                К текущему месяцу
              </button>
            )}
          </div>
          <button type="button" className="icon-btn" aria-label="Следующий месяц" onClick={() => shiftMonth(1)}>
            <ChevronRightIcon className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 grid grid-cols-7 text-center text-[11px] font-semibold uppercase tracking-wide text-slate-400">
          {WEEKDAYS_SHORT.map((label) => (
            <div key={label} className="py-1">
              {label}
            </div>
          ))}
        </div>

        {monthQuery.isLoading && <Spinner label="Загружаем месяц…" />}
        {monthQuery.isError && (
          <div className="mt-3">
            <ErrorCard
              text={
                monthQuery.error instanceof ApiError
                  ? monthQuery.error.message
                  : 'Не удалось загрузить историю месяца.'
              }
            />
          </div>
        )}
        {!monthQuery.isLoading && !monthQuery.isError && (
          <div className="mt-1 grid grid-cols-7 gap-y-1">
            {cells.map((day, index) => {
              if (day === null) return <div key={`blank-${index}`} className="h-12" />
              const iso = isoFromParts(anchor.year, anchor.month, day)
              const daySummary = byDate.get(iso)
              if (!daySummary) {
                return (
                  <div key={iso} className="flex h-12 items-center justify-center">
                    <span className="text-sm text-slate-400">{day}</span>
                  </div>
                )
              }
              const style = DAY_STYLE[daySummary.color] ?? DAY_STYLE.blue
              return (
                <div key={iso} className="flex h-12 items-center justify-center">
                  <Link
                    to={`/history/${iso}`}
                    aria-label={`${day} число: ${style.label}${daySummary.count > 1 ? `, уборок: ${daySummary.count}` : ''}`}
                    title={`${style.label}${daySummary.count > 1 ? ` · уборок: ${daySummary.count}` : ''}`}
                    className="relative inline-flex h-11 w-11 items-center justify-center rounded-full transition hover:scale-105"
                  >
                    <span
                      className={
                        'flex h-9 w-9 items-center justify-center rounded-full text-sm font-bold ' +
                        style.circle
                      }
                    >
                      {day}
                    </span>
                    <span
                      className={
                        'absolute right-0 top-0 flex h-[18px] w-[18px] items-center justify-center rounded-full border bg-white text-[10px] font-black leading-none ' +
                        style.badge
                      }
                    >
                      {style.symbol}
                    </span>
                  </Link>
                </div>
              )
            })}
          </div>
        )}
      </section>

      <section className="card mt-4 p-4">
        <h2 className="text-xs font-bold uppercase tracking-wide text-slate-500">Обозначения</h2>
        <ul className="mt-3 grid gap-2 sm:grid-cols-2">
          {(['green', 'yellow', 'red', 'blue', 'grey'] as DayColor[]).map((color) => {
            const style = DAY_STYLE[color]
            return (
              <li key={color} className="flex items-center gap-2.5 text-sm text-slate-600">
                <span className="relative inline-flex h-7 w-7 items-center justify-center">
                  <span className={'flex h-7 w-7 items-center justify-center rounded-full text-xs font-bold ' + style.legend}>
                    {style.symbol === '●' ? '' : style.symbol}
                  </span>
                </span>
                {style.label}
              </li>
            )
          })}
        </ul>
      </section>

      {!monthQuery.isLoading && !monthQuery.isError && (monthQuery.data?.items.length ?? 0) === 0 && (
        <p className="mt-4 text-center text-sm text-slate-500">В этом месяце уборок нет.</p>
      )}
    </PageShell>
  )
}
