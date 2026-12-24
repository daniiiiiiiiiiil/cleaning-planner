import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import {
  MONTHS_GENITIVE,
  MONTHS_NOMINATIVE,
  WEEKDAYS_SHORT,
  addDaysIso,
  dayMonthFromIso,
  firstWeekdayOffset,
  fullDateFromIso,
  isoFromParts,
  monthStartIso,
  parseIso,
  weekdayLabel,
} from '../lib/dates'
import { DAY_COLOR_ORDER, DAY_PRESENTATION, dayPresentation } from '../lib/calendar'
import { useDashboardQuery, useMeQuery } from '../lib/queries'
import type { CleaningSummary, DayColor } from '../lib/types'
import { AddCleaningDialog } from '../components/AddCleaningDialog'
import { ErrorCard, Spinner, StatusChip } from '../components/ui'
import {
  ChevronLeftIcon,
  ChevronRightIcon,
  PlusIcon,
  UserIcon,
} from '../components/Icons'

interface CalendarMonthResponse {
  start: string
  end: string
  items: CleaningSummary[]
  days: { date: string; color: DayColor; count: number; cleanings: CleaningSummary[] }[]
}

interface DaySummary {
  date: string
  color: DayColor
  count: number
  cleanings: CleaningSummary[]
}

function isIso(value: string | null): value is string {
  return Boolean(value && /^\d{4}-\d{2}-\d{2}$/.test(value))
}

function dayLabelParts(iso: string) {
  return parseIso(iso)
}

export function CalendarPage() {
  const dashboard = useDashboardQuery()
  const meQuery = useMeQuery()
  const [searchParams, setSearchParams] = useSearchParams()
  const [addDate, setAddDate] = useState<string | null>(null)
  const today = dashboard.data?.today ?? null
  const responsible = meQuery.data?.is_cleaning_responsible === true

  const monthParam = searchParams.get('month')
  const monthFromUrl =
      monthParam && /^\d{4}-\d{2}$/.test(monthParam)
          ? { year: Number(monthParam.slice(0, 4)), month: Number(monthParam.slice(5, 7)) - 1 }
          : null
  const anchor = monthFromUrl ?? (today ? (() => {
    const parsed = parseIso(today)
    return { year: parsed.year, month: parsed.month }
  })() : null)
  const rawDate = searchParams.get('date')
  const selectedDate = isIso(rawDate)
      ? rawDate
      : !monthParam && today
          ? today
          : null

  const gridStart = anchor
      ? addDaysIso(monthStartIso(anchor.year, anchor.month), -firstWeekdayOffset(anchor.year, anchor.month))
      : null
  const gridEnd = gridStart ? addDaysIso(gridStart, 41) : null

  const calendarQuery = useQuery<CalendarMonthResponse>({
    queryKey: ['calendar', gridStart, gridEnd],
    queryFn: () => api<CalendarMonthResponse>(`/cleanings?start=${gridStart}&end=${gridEnd}`),
    enabled: Boolean(gridStart && gridEnd),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })

  const byDate = useMemo(() => {
    const map = new Map<string, DaySummary>()
    for (const day of calendarQuery.data?.days ?? []) map.set(day.date, day)
    return map
  }, [calendarQuery.data])

  function updateQuery(updates: Record<string, string | null>) {
    const next = new URLSearchParams(searchParams)
    for (const [key, value] of Object.entries(updates)) {
      if (value === null) next.delete(key)
      else next.set(key, value)
    }
    setSearchParams(next)
  }

  function shiftMonth(delta: number) {
    if (!anchor) return
    const next = new Date(Date.UTC(anchor.year, anchor.month + delta, 1))
    updateQuery({
      month: `${next.getUTCFullYear()}-${String(next.getUTCMonth() + 1).padStart(2, '0')}`,
      date: null,
    })
  }

  function goToday() {
    if (!today) return
    updateQuery({ month: null, date: today })
  }

  function selectDay(iso: string) {
    updateQuery({ month: iso.slice(0, 7), date: iso })
  }

  if (!today || !anchor) {
    return (
        <div className="container-app pt-8">
          {dashboard.isError ? (
              <ErrorCard
                  text={dashboard.error instanceof ApiError ? dashboard.error.message : 'Не удалось загрузить календарь.'}
              />
          ) : (
              <Spinner label="Загружаем календарь…" />
          )}
        </div>
    )
  }

  const cells = Array.from({ length: 42 }, (_, index) => (gridStart ? addDaysIso(gridStart, index) : null))
  const selectedDay = selectedDate ? byDate.get(selectedDate) : undefined
  const monthTitle = `${MONTHS_NOMINATIVE[anchor.month]} ${anchor.year}`
  const selectedIsFutureOrToday = selectedDate !== null && selectedDate >= today
  const nearest = dashboard.data?.nearest ?? null

  return (
      <div className="container-app pt-6 sm:pt-8">
        <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="eyebrow">Офис-бот · {today === selectedDate ? 'сегодня' : 'расписание'}</p>
            <h1 className="mt-1 text-[32px] font-semibold leading-[1.1] tracking-[-0.04em] text-ink sm:text-[44px]">
              Календарь
            </h1>
            <p className="mt-1.5 max-w-xl text-sm leading-relaxed text-slate-500">
              Выберите день, чтобы посмотреть уборки и открыть чек-лист.
            </p>
          </div>
        </div>

        <div className="card mb-4 flex flex-wrap items-center justify-between gap-3 p-4 sm:p-5" aria-label="Ближайшая уборка">
          {nearest ? (
            <>
              <div>
                <p className="eyebrow">Ближайшая уборка</p>
                <p className="mt-1 text-lg font-semibold tracking-[-0.02em] text-ink">
                  {dayMonthFromIso(nearest.date)}
                  {nearest.date === today ? ' · сегодня' : ''}
                </p>
                <p className="mt-0.5 text-sm text-slate-500">
                  {nearest.status_label} · {nearest.start_time} · {nearest.place}
                  {nearest.executor ? ` · ${nearest.executor.name}` : ' · исполнитель не назначен'}
                </p>
              </div>
              {nearest.date === today && (
                <Link to={`/checklist/${nearest.id}`} className="btn-primary">
                  Открыть чек-лист
                </Link>
              )}
            </>
          ) : (
            <p className="text-sm text-slate-500">Ближайшая уборка пока не назначена.</p>
          )}
        </div>

        <div className="grid items-start gap-4 md:grid-cols-[minmax(0,1.55fr)_minmax(270px,0.75fr)]">
          <section className="card p-4 sm:p-5" aria-label="Календарь уборок">
            <div className="flex items-center justify-between gap-2">
              <button
                  type="button"
                  className="icon-btn"
                  aria-label="Предыдущий месяц"
                  onClick={() => shiftMonth(-1)}
              >
                <ChevronLeftIcon className="h-4 w-4" />
              </button>
              <div className="flex min-w-0 flex-1 flex-col items-center">
                <h2 className="text-center text-[20px] font-semibold tracking-[-0.03em] text-ink sm:text-[24px]">
                  {monthTitle}
                </h2>
                <button type="button" className="mt-0.5 text-xs font-medium text-slate-500 hover:text-ink" onClick={goToday}>
                  Сегодня
                </button>
              </div>
              <button
                  type="button"
                  className="icon-btn"
                  aria-label="Следующий месяц"
                  onClick={() => shiftMonth(1)}
              >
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

            {calendarQuery.isLoading && <Spinner label="Загружаем месяц…" />}
            {calendarQuery.isError && (
                <div className="mt-3">
                  <ErrorCard
                      text={calendarQuery.error instanceof ApiError ? calendarQuery.error.message : 'Не удалось загрузить календарь.'}
                  />
                </div>
            )}
            {!calendarQuery.isLoading && !calendarQuery.isError && (
                <div className="mt-1 grid grid-cols-7 gap-1 sm:gap-1.5" role="grid" aria-label={monthTitle}>
                  {cells.map((iso) => {
                    if (!iso) return <div key="blank" className="aspect-square" />
                    const day = dayLabelParts(iso)
                    const outside = day.month !== anchor.month || day.year !== anchor.year
                    const daySummary = byDate.get(iso)
                    const presentation = dayPresentation(daySummary?.color)
                    const isToday = iso === today
                    const isSelected = iso === selectedDate
                    const statusText = daySummary ? presentation.label : 'Уборок нет'
                    return (
                        <button
                            type="button"
                            key={iso}
                            role="gridcell"
                            aria-label={`${daysShort(iso, day)}: ${statusText}${daySummary && daySummary.count > 1 ? `, уборок: ${daySummary.count}` : ''}`}
                            aria-pressed={isSelected}
                            title={`${statusText}${daySummary && daySummary.count > 1 ? ` · уборок: ${daySummary.count}` : ''}`}
                            onClick={() => selectDay(iso)}
                            className={
                                'relative flex aspect-square min-h-[44px] w-full flex-col items-center justify-center gap-0.5 rounded-lg border border-transparent text-[15px] font-semibold tabular-nums transition sm:text-base ' +
                                (isToday
                                    ? 'bg-ink text-white '
                                    : isSelected
                                        ? 'border-ink bg-[#f5f5f5] text-ink '
                                        : outside
                                            ? 'text-slate-300 hover:bg-slate-50 '
                                            : 'text-ink hover:bg-[#f5f5f5] ') +
                                (isSelected && isToday ? 'ring-2 ring-ink ring-offset-2 ' : '')
                            }
                        >
                          <span>{day.day}</span>
                          {daySummary && (
                              <span
                                  className={
                                      'block h-1.5 w-1.5 rounded-full ' +
                                      (isToday ? 'bg-white' : presentation.dot)
                                  }
                                  aria-hidden="true"
                              />
                          )}
                        </button>
                    )
                  })}
                </div>
            )}

            <div className="mt-5 border-t border-[#f3f4f6] pt-4">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">Статусы дней</p>
              <ul className="mt-2.5 flex flex-wrap gap-x-4 gap-y-2">
                {DAY_COLOR_ORDER.map((color) => (
                    <li key={color} className="flex items-center gap-2 text-xs text-slate-600">
                      <span className={'h-2.5 w-2.5 shrink-0 rounded-full ' + DAY_PRESENTATION[color].legend} aria-hidden="true" />
                      <span>{DAY_PRESENTATION[color].label}</span>
                    </li>
                ))}
              </ul>
            </div>
          </section>

          <DayPanel
              date={selectedDate}
              today={today}
              day={selectedDay}
              loading={calendarQuery.isLoading}
              responsible={responsible}
              selectedIsFutureOrToday={selectedIsFutureOrToday}
              onCreate={() => selectedDate && setAddDate(selectedDate)}
          />
        </div>

        <AddCleaningDialog date={addDate} onClose={() => setAddDate(null)} />
      </div>
  )
}

function daysShort(iso: string, parsed: { year: number; month: number; day: number }): string {
  return `${parsed.day} ${MONTHS_GENITIVE[parsed.month]} ${parsed.year}`
}

interface DayPanelProps {
  date: string | null
  today: string
  day: DaySummary | undefined
  loading: boolean
  responsible: boolean
  selectedIsFutureOrToday: boolean
  onCreate: () => void
}

function DayPanel({ date, today, day, loading, responsible, selectedIsFutureOrToday, onCreate }: DayPanelProps) {
  if (!date) {
    return (
        <aside className="card p-5" aria-label="День">
          <p className="text-sm leading-relaxed text-slate-500">Нажмите на день в календаре — здесь появится его статус и уборки.</p>
        </aside>
    )
  }
  const presentation = dayPresentation(day?.color)
  return (
      <aside className="card overflow-hidden" aria-label="День" data-date={date}>
        <div className="border-b border-[#f3f4f6] p-5">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-400">{weekdayLabel(date)}</p>
          <h2 className="mt-1 text-[24px] font-semibold tracking-[-0.03em] text-ink">{dayMonthFromIso(date)}</h2>
          <p className="mt-0.5 text-xs text-slate-500">{fullDateFromIso(date)}{date === today ? ' · сегодня' : ''}</p>
          <div className="mt-3 flex items-center gap-2">
            {day ? (
                <span className="flex items-center gap-2 text-sm font-semibold text-ink">
              <span className={'h-2.5 w-2.5 rounded-full ' + presentation.dot} aria-hidden="true" />
                  {presentation.label}
            </span>
            ) : !loading ? (
                <span className="text-sm font-medium text-slate-500">Уборок нет</span>
            ) : null}
          </div>
          {day && day.count > 1 && <p className="mt-2 text-xs text-slate-500">Уборок в этот день: {day.count}</p>}
        </div>

        <div className="space-y-3 p-4">
          {loading && <Spinner label="Загружаем день…" />}
          {!loading && day?.cleanings.map((cleaning) => (
              <article key={cleaning.id} className="rounded-xl border border-[#e5e7eb] bg-[#f8f9fa] p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <p className="font-semibold text-ink">
                    {cleaning.start_time} · {cleaning.place}
                  </p>
                  <StatusChip status={cleaning.status} label={cleaning.status_label} />
                </div>
                <p className="mt-1.5 text-sm text-slate-600">{cleaning.template_name ?? 'Уборка офиса'}</p>
                <p className="mt-1 flex items-center gap-1.5 text-xs text-slate-500">
                  <UserIcon className="h-3.5 w-3.5" />
                  {cleaning.executor ? cleaning.executor.name : 'Исполнитель не назначен'}
                </p>
                <Link to={`/checklist/${cleaning.id}`} className="btn-primary btn-sm mt-3 w-full">
                  Открыть чек-лист
                </Link>
              </article>
          ))}
          {!loading && !day?.cleanings.length && (
              <p className="text-sm leading-relaxed text-slate-500">На этот день уборка не назначена.</p>
          )}
          {responsible && selectedIsFutureOrToday && (
              <button type="button" className="btn-secondary w-full" onClick={onCreate}>
                <PlusIcon className="h-4 w-4" />
                Создать уборку
              </button>
          )}
        </div>
      </aside>
  )
}
