import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import { addDaysIso, weekdayLabel, WEEKDAYS_SHORT } from '../lib/dates'
import type { CleaningSummary, ExecutorsResponse, RepeatInfo, ScheduleOverview } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { ConfirmDialog, Dialog, ErrorCard, FieldError, PageShell, Spinner, StatusChip } from '../components/ui'
import { ClockIcon, PlusIcon, UserIcon } from '../components/Icons'

function weekdayList(days: number[]): string {
  return days
    .slice()
    .sort((a, b) => a - b)
    .map((day) => WEEKDAYS_SHORT[day])
    .join(', ')
}

export function SchedulePage({ embedded = false }: { embedded?: boolean } = {}) {
  const queryClient = useQueryClient()
  const toast = useToast()
  const handleError = useMutationError()

  const scheduleQuery = useQuery<ScheduleOverview>({
    queryKey: ['schedule'],
    queryFn: () => api<ScheduleOverview>('/schedule'),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })
  const executorsQuery = useQuery<ExecutorsResponse>({
    queryKey: ['executors'],
    queryFn: () => api<ExecutorsResponse>('/executors'),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })
  const schedule = scheduleQuery.data
  const activeExecutors = (executorsQuery.data?.items ?? []).filter((item) => !item.is_revoked)
  const templates = schedule?.templates ?? []

  const [addOpen, setAddOpen] = useState(false)
  const [moveTarget, setMoveTarget] = useState<CleaningSummary | null>(null)
  const [executorTarget, setExecutorTarget] = useState<CleaningSummary | null>(null)
  const [cancelTarget, setCancelTarget] = useState<CleaningSummary | null>(null)
  const [formDate, setFormDate] = useState('')
  const [formExecutor, setFormExecutor] = useState('')
  const [formTemplate, setFormTemplate] = useState('')
  const [formTime, setFormTime] = useState('09:00')
  const [formPlace, setFormPlace] = useState('Офис')
  const [formError, setFormError] = useState<string | null>(null)
  const [formSaving, setFormSaving] = useState(false)

  const [repeatOpen, setRepeatOpen] = useState(false)
  const [repeatWeekdays, setRepeatWeekdays] = useState<number[]>([])
  const [repeatExecutor, setRepeatExecutor] = useState('')
  const [repeatTemplate, setRepeatTemplate] = useState('')
  const [repeatTime, setRepeatTime] = useState('09:00')
  const [repeatPlace, setRepeatPlace] = useState('Офис')
  const [repeatCount, setRepeatCount] = useState('8')
  const [repeatError, setRepeatError] = useState<string | null>(null)
  const [repeatSaving, setRepeatSaving] = useState(false)
  const [stopTarget, setStopTarget] = useState<RepeatInfo | null>(null)
  const [stopPending, setStopPending] = useState(false)

  useEffect(() => {
    if (!schedule) return
    if (!formTemplate && schedule.templates.length > 0) setFormTemplate(String(schedule.templates[0].id))
    if (!repeatTemplate && schedule.templates.length > 0) setRepeatTemplate(String(schedule.templates[0].id))
  }, [schedule?.templates, formTemplate, repeatTemplate])

  if (scheduleQuery.isLoading) {
    return (
      <PageShell title="Расписание" backFallback="/">
        <Spinner />
      </PageShell>
    )
  }
  if (scheduleQuery.isError || !schedule) {
    return (
      <PageShell title="Расписание" backFallback="/">
        <ErrorCard
          text={
            scheduleQuery.error instanceof ApiError
              ? scheduleQuery.error.message
              : 'Не удалось загрузить расписание.'
          }
        />
      </PageShell>
    )
  }

  const minDate = schedule.today
  const maxDate = addDaysIso(schedule.today, 366)
  const noActiveExecutors = !executorsQuery.isLoading && activeExecutors.length === 0

  function refreshAfterMutation() {
    void queryClient.invalidateQueries({
      predicate: (query) =>
        ['schedule', 'dashboard', 'history', 'cleaning', 'day', 'executors', 'repeats'].includes(
          String(query.queryKey[0]),
        ),
    })
  }

  function openAdd() {
    setFormDate(addDaysIso(schedule!.today, 1))
    setFormExecutor('')
    setFormTemplate(schedule!.templates[0] ? String(schedule!.templates[0].id) : '')
    setFormTime('09:00')
    setFormPlace('Офис')
    setFormError(null)
    setAddOpen(true)
  }

  function openRepeat() {
    setRepeatWeekdays([])
    setRepeatExecutor('')
    setRepeatTemplate(schedule!.templates[0] ? String(schedule!.templates[0].id) : '')
    setRepeatTime('09:00')
    setRepeatPlace('Офис')
    setRepeatCount('8')
    setRepeatError(null)
    setRepeatOpen(true)
  }

  function openMove(cleaning: CleaningSummary) {
    setFormDate(cleaning.date)
    setFormError(null)
    setMoveTarget(cleaning)
  }

  function openExecutorDialog(cleaning: CleaningSummary) {
    const currentId = cleaning.executor ? String(cleaning.executor.id) : ''
    setFormExecutor(activeExecutors.some((executor) => String(executor.id) === currentId) ? currentId : '')
    setFormError(null)
    setExecutorTarget(cleaning)
  }

  async function submitAdd(event: FormEvent) {
    event.preventDefault()
    if (!schedule || formSaving) return
    setFormError(null)
    if (!formDate) return setFormError('Дата уборки: укажите дату')
    if (!formTime) return setFormError('Время начала: укажите время')
    if (!formPlace.trim()) return setFormError('Место: укажите место')
    setFormSaving(true)
    try {
      await api('/schedule/one-off', {
        method: 'POST',
        body: {
          date: formDate,
          executor_id: formExecutor ? Number(formExecutor) : null,
          template_id: formTemplate ? Number(formTemplate) : null,
          start_time: formTime,
          place: formPlace,
        },
      })
      setAddOpen(false)
      refreshAfterMutation()
      toast.push('Уборка назначена', 'success')
    } catch (error) {
      if (error instanceof ApiError && (error.status === 422 || error.status === 409)) {
        setFormError(error.message)
      } else {
        handleError(error)
      }
    } finally {
      setFormSaving(false)
    }
  }

  async function submitRepeat(event: FormEvent) {
    event.preventDefault()
    if (repeatSaving) return
    setRepeatError(null)
    if (repeatWeekdays.length === 0) return setRepeatError('Дни недели: выберите хотя бы один день')
    const count = Number(repeatCount)
    if (!Number.isInteger(count) || count < 1 || count > 100) {
      return setRepeatError('Количество повторов: от 1 до 100')
    }
    if (!repeatPlace.trim()) return setRepeatError('Место: укажите место')
    setRepeatSaving(true)
    try {
      await api('/repeats', {
        method: 'POST',
        body: {
          executor_id: repeatExecutor ? Number(repeatExecutor) : null,
          template_id: repeatTemplate ? Number(repeatTemplate) : null,
          start_time: repeatTime,
          place: repeatPlace,
          weekdays: [...repeatWeekdays].sort((a, b) => a - b),
          count,
        },
      })
      setRepeatOpen(false)
      refreshAfterMutation()
      toast.push('Повтор создан', 'success')
    } catch (error) {
      if (error instanceof ApiError && (error.status === 422 || error.status === 409)) {
        setRepeatError(error.message)
      } else {
        handleError(error)
      }
    } finally {
      setRepeatSaving(false)
    }
  }

  async function confirmStop() {
    if (!stopTarget || stopPending) return
    setStopPending(true)
    try {
      await api(`/repeats/${stopTarget.id}/stop`, {
        method: 'POST',
        body: { version: stopTarget.version },
      })
      setStopTarget(null)
      refreshAfterMutation()
      toast.push('Повтор остановлен', 'success')
    } catch (error) {
      setStopTarget(null)
      handleError(error)
    } finally {
      setStopPending(false)
    }
  }

  async function submitMove(event: FormEvent) {
    event.preventDefault()
    if (!moveTarget || formSaving) return
    setFormError(null)
    if (!formDate) return setFormError('Дата уборки: укажите дату')
    setFormSaving(true)
    try {
      await api(`/cleanings/${moveTarget.id}/move`, {
        method: 'POST',
        body: { date: formDate, version: moveTarget.version },
      })
      setMoveTarget(null)
      refreshAfterMutation()
      toast.push('Уборка перенесена', 'success')
    } catch (error) {
      if (error instanceof ApiError && (error.status === 422 || error.status === 409)) {
        setFormError(error.message)
      } else {
        handleError(error)
      }
    } finally {
      setFormSaving(false)
    }
  }

  async function submitExecutor(event: FormEvent) {
    event.preventDefault()
    if (!executorTarget || formSaving) return
    setFormError(null)
    setFormSaving(true)
    try {
      await api(`/cleanings/${executorTarget.id}/executor`, {
        method: 'PATCH',
        body: { executor_id: formExecutor ? Number(formExecutor) : null, version: executorTarget.version },
      })
      setExecutorTarget(null)
      refreshAfterMutation()
      toast.push('Исполнитель изменён', 'success')
    } catch (error) {
      if (error instanceof ApiError && (error.status === 422 || error.status === 409)) {
        setFormError(error.message)
      } else {
        handleError(error)
      }
    } finally {
      setFormSaving(false)
    }
  }

  async function confirmCancel() {
    if (!cancelTarget) return
    setFormSaving(true)
    try {
      await api(`/cleanings/${cancelTarget.id}/cancel`, {
        method: 'POST',
        body: { version: cancelTarget.version },
      })
      setCancelTarget(null)
      refreshAfterMutation()
      toast.push('Уборка отменена', 'success')
    } catch (error) {
      setCancelTarget(null)
      handleError(error)
    } finally {
      setFormSaving(false)
    }
  }

  function toggleRepeatDay(day: number) {
    setRepeatWeekdays((current) =>
      current.includes(day) ? current.filter((item) => item !== day) : [...current, day].sort((a, b) => a - b),
    )
  }

  return (
    <PageShell
      title="Расписание"
      backFallback="/"
      embedded={embedded}
      right={
        embedded ? undefined : (
          <Link to="/schedule/reminder" className="btn-secondary btn-sm">
            <ClockIcon className="h-4 w-4" />
            Напоминание
          </Link>
        )
      }
    >
      <section className="card p-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="section-title">Повторы</h2>
            <p className="mt-1 text-xs leading-relaxed text-slate-500">
              У каждого повтора свои исполнитель, шаблон, время, место, дни недели и количество уборок.
              Повторы не влияют друг на друга.
            </p>
          </div>
          <button type="button" className="btn-primary btn-sm shrink-0" onClick={openRepeat}>
            <PlusIcon className="h-4 w-4" />
            Добавить повтор
          </button>
        </div>

        {schedule.repeats.length === 0 ? (
          <p className="mt-4 text-sm leading-relaxed text-slate-500">
            Повторов пока нет. Добавьте повтор — все выбранные уборки появятся в расписании сразу.
          </p>
        ) : (
          <div className="mt-4 space-y-3">
            {schedule.repeats.map((repeat) => (
              <article key={repeat.id} className="rounded-2xl border border-slate-200 p-4">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <p className="font-bold text-slate-900">{repeat.template_name ?? 'Без шаблона'}</p>
                    <p className="mt-0.5 text-sm text-slate-600">
                      {weekdayList(repeat.weekdays)} · {repeat.start_time} · {repeat.place}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">
                      {repeat.executor ? repeat.executor.name : 'Исполнитель не назначен'} · создано{' '}
                      {repeat.created_count} из {repeat.total_count}
                    </p>
                  </div>
                  <span
                    className={
                      'chip shrink-0 ' +
                      (repeat.is_active ? 'bg-brand-100 text-brand-800' : 'bg-slate-100 text-slate-500')
                    }
                  >
                    {repeat.is_active ? 'Активен' : 'Остановлен'}
                  </span>
                </div>
                {repeat.is_active && (
                  <button
                    type="button"
                    className="btn-ghost btn-sm mt-2 text-rose-600"
                    onClick={() => setStopTarget(repeat)}
                  >
                    Остановить повтор
                  </button>
                )}
              </article>
            ))}
          </div>
        )}
        <p className="mt-3 text-xs leading-relaxed text-slate-500">
          «Остановить повтор» только прекращает создание новых уборок по этой серии. Уже созданные
          уборки остаются в расписании — отменить их можно по одной.
        </p>
      </section>

      <div className="mb-3 mt-7 flex items-center justify-between gap-3">
        <h2 className="section-title">Ближайшие уборки</h2>
        <button type="button" className="btn-primary btn-sm" onClick={openAdd}>
          <PlusIcon className="h-4 w-4" />
          Добавить дату
        </button>
      </div>

      {schedule.cleanings.length === 0 ? (
        <div className="card p-6 text-center">
          <p className="text-base font-semibold text-slate-900">Уборок пока нет</p>
          <p className="mt-1 text-sm leading-relaxed text-slate-500">
            Добавьте дату или создайте повтор — уборки появятся здесь.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {schedule.cleanings.map((cleaning) => (
            <article key={cleaning.id} className="card p-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-xl font-bold leading-none text-slate-900">{cleaning.date_label}</p>
                  <p className="mt-1.5 text-xs text-slate-500">
                    {weekdayLabel(cleaning.date)} · {cleaning.start_time} · {cleaning.place}
                  </p>
                </div>
                <StatusChip status={cleaning.status} label={cleaning.status_label} />
              </div>
              <p className="mt-2 text-sm font-medium text-slate-700">
                Шаблон: {cleaning.template_name ?? '—'}
              </p>
              <div className="mt-3 space-y-1.5 text-sm">
                <p className="flex flex-wrap items-center gap-1.5 text-slate-700">
                  <UserIcon className="h-4 w-4 text-slate-400" />
                  {cleaning.executor ? (
                    <>
                      <span className="font-medium">{cleaning.executor.name}</span>
                      {cleaning.executor.is_revoked && <span className="chip bg-rose-100 text-rose-700">Ссылка отозвана</span>}
                    </>
                  ) : (
                    <span className="font-medium text-amber-700">Исполнитель не назначен</span>
                  )}
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={
                      'chip ' +
                      (cleaning.calendar_state === 'synced'
                        ? 'bg-emerald-50 text-emerald-800'
                        : 'bg-amber-100 text-amber-800')
                    }
                  >
                    {cleaning.calendar_label}
                  </span>
                  {cleaning.items_total > 0 && (
                    <span className="text-xs text-slate-500">
                      выполнено {cleaning.items_done} из {cleaning.items_total}
                    </span>
                  )}
                </div>
                {cleaning.reminder_failed_text && (
                  <p className="rounded-xl bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700">
                    {cleaning.reminder_failed_text}
                  </p>
                )}
                {cleaning.executor_notification_failed_text && (
                  <p className="rounded-xl bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700">
                    {cleaning.executor_notification_failed_text}
                  </p>
                )}
              </div>

              {cleaning.status === 'planned' && (
                <div className="mt-3 flex flex-wrap gap-2 border-t border-slate-100 pt-3">
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    onClick={() => openExecutorDialog(cleaning)}
                  >
                    Изменить исполнителя
                  </button>
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    disabled={cleaning.is_today}
                    title={cleaning.is_today ? 'Сегодняшнюю уборку перенести нельзя' : undefined}
                    onClick={() => openMove(cleaning)}
                  >
                    Перенести
                  </button>
                  <button
                    type="button"
                    className="btn-ghost btn-sm text-rose-600"
                    onClick={() => {
                      setFormError(null)
                      setCancelTarget(cleaning)
                    }}
                  >
                    Отменить уборку
                  </button>
                </div>
              )}
              {cleaning.is_today && (cleaning.status === 'planned' || cleaning.status === 'in_progress') && (
                <Link to={`/cleaning/${cleaning.id}`} className="btn-primary btn-sm mt-3 w-full">
                  Открыть чек-лист
                </Link>
              )}
            </article>
          ))}
        </div>
      )}

      <Dialog
        open={addOpen}
        title="Добавить уборку"
        onClose={() => {
          if (!formSaving) setAddOpen(false)
        }}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" disabled={formSaving} onClick={() => setAddOpen(false)}>
              Отмена
            </button>
            <button type="submit" form="add-date-form" className="btn-primary flex-1" disabled={formSaving}>
              {formSaving ? 'Сохраняем…' : 'Сохранить'}
            </button>
          </>
        }
      >
        <form id="add-date-form" onSubmit={submitAdd} noValidate>
          <label className="label" htmlFor="add-date">
            Дата уборки
          </label>
          <input
            id="add-date"
            type="date"
            className="input"
            min={minDate}
            max={maxDate}
            value={formDate}
            onChange={(event) => setFormDate(event.target.value)}
          />
          <label className="label mt-4" htmlFor="add-template">
            Шаблон
          </label>
          <select
            id="add-template"
            className="input"
            value={formTemplate}
            onChange={(event) => setFormTemplate(event.target.value)}
          >
            {templates.map((template) => (
              <option key={template.id} value={String(template.id)} disabled={template.is_empty}>
                {template.name} · {template.total_items} пунктов
              </option>
            ))}
          </select>
          <label className="label mt-4" htmlFor="add-executor">
            Исполнитель
          </label>
          <select
            id="add-executor"
            className="input"
            value={formExecutor}
            onChange={(event) => setFormExecutor(event.target.value)}
          >
            <option value="">Без исполнителя</option>
            {activeExecutors.map((executor) => (
              <option key={executor.id} value={String(executor.id)}>
                {executor.name}
              </option>
            ))}
          </select>
          <div className="mt-4 grid grid-cols-2 gap-3">
            <div>
              <label className="label" htmlFor="add-time">
                Время начала
              </label>
              <input
                id="add-time"
                type="time"
                className="input"
                value={formTime}
                onChange={(event) => setFormTime(event.target.value)}
              />
            </div>
            <div>
              <label className="label" htmlFor="add-place">
                Место
              </label>
              <input
                id="add-place"
                className="input"
                value={formPlace}
                maxLength={200}
                onChange={(event) => setFormPlace(event.target.value)}
              />
            </div>
          </div>
          <FieldError message={formError} />
          <p className="mt-2 text-xs leading-relaxed text-slate-500">
            На одну дату можно назначить несколько уборок. Точная копия с тем же исполнителем, датой,
            временем и местом запрещена.
          </p>
        </form>
      </Dialog>

      <Dialog
        open={repeatOpen}
        title="Новый повтор"
        onClose={() => {
          if (!repeatSaving) setRepeatOpen(false)
        }}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" disabled={repeatSaving} onClick={() => setRepeatOpen(false)}>
              Отмена
            </button>
            <button type="submit" form="repeat-form" className="btn-primary flex-1" disabled={repeatSaving}>
              {repeatSaving ? 'Создаём…' : 'Создать'}
            </button>
          </>
        }
      >
        <form id="repeat-form" onSubmit={submitRepeat} noValidate>
          <label className="label" htmlFor="repeat-template">
            Шаблон
          </label>
          <select
            id="repeat-template"
            className="input"
            value={repeatTemplate}
            onChange={(event) => setRepeatTemplate(event.target.value)}
          >
            {templates.map((template) => (
              <option key={template.id} value={String(template.id)} disabled={template.is_empty}>
                {template.name} · {template.total_items} пунктов
              </option>
            ))}
          </select>
          <label className="label mt-4" htmlFor="repeat-executor">
            Исполнитель
          </label>
          <select
            id="repeat-executor"
            className="input"
            value={repeatExecutor}
            onChange={(event) => setRepeatExecutor(event.target.value)}
          >
            <option value="">Без исполнителя</option>
            {activeExecutors.map((executor) => (
              <option key={executor.id} value={String(executor.id)}>
                {executor.name}
              </option>
            ))}
          </select>
          <div className="mt-4 grid grid-cols-2 gap-3">
            <div>
              <label className="label" htmlFor="repeat-time">
                Время начала
              </label>
              <input
                id="repeat-time"
                type="time"
                className="input"
                value={repeatTime}
                onChange={(event) => setRepeatTime(event.target.value)}
              />
            </div>
            <div>
              <label className="label" htmlFor="repeat-place">
                Место
              </label>
              <input
                id="repeat-place"
                className="input"
                value={repeatPlace}
                maxLength={200}
                onChange={(event) => setRepeatPlace(event.target.value)}
              />
            </div>
          </div>
          <label className="label mt-4">Дни недели</label>
          <div className="flex flex-wrap gap-2" role="group" aria-label="Дни недели">
            {WEEKDAYS_SHORT.map((label, index) => {
              const active = repeatWeekdays.includes(index)
              return (
                <button
                  key={label}
                  type="button"
                  aria-pressed={active}
                  disabled={repeatSaving}
                  onClick={() => toggleRepeatDay(index)}
                  className={
                    'h-11 min-w-[42px] rounded-xl border px-3 text-sm font-semibold transition ' +
                    (active
                      ? 'border-brand-700 bg-brand-700 text-white'
                      : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50')
                  }
                >
                  {label}
                </button>
              )
            })}
          </div>
          <label className="label mt-4" htmlFor="repeat-count">
            Количество повторов
          </label>
          <input
            id="repeat-count"
            type="number"
            min={1}
            max={100}
            className="input"
            value={repeatCount}
            onChange={(event) => setRepeatCount(event.target.value)}
          />
          <p className="mt-1.5 text-xs text-slate-500">От 1 до 100 — сколько уборок создать.</p>
          <FieldError message={repeatError} />
          {noActiveExecutors && (
            <p className="mt-2 text-xs text-slate-500">
              Зарегистрированных исполнителей пока нет.{' '}
              <Link to="/executors" className="font-semibold text-brand-700">
                Добавить исполнителя
              </Link>
            </p>
          )}
        </form>
      </Dialog>

      <Dialog
        open={moveTarget !== null}
        title="Перенести уборку"
        onClose={() => {
          if (!formSaving) setMoveTarget(null)
        }}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" disabled={formSaving} onClick={() => setMoveTarget(null)}>
              Отмена
            </button>
            <button type="submit" form="move-date-form" className="btn-primary flex-1" disabled={formSaving}>
              {formSaving ? 'Переносим…' : 'Сохранить'}
            </button>
          </>
        }
      >
        <p className="mb-3 text-sm text-slate-500">
          Сейчас: <span className="font-medium text-slate-700">{moveTarget?.date_label}</span>
        </p>
        <form id="move-date-form" onSubmit={submitMove} noValidate>
          <label className="label" htmlFor="move-date">
            Новая дата
          </label>
          <input
            id="move-date"
            type="date"
            className="input"
            min={minDate}
            max={maxDate}
            value={formDate}
            onChange={(event) => setFormDate(event.target.value)}
          />
          <FieldError message={formError} />
          <p className="mt-1.5 text-xs leading-relaxed text-slate-500">
            Прежняя ссылка исполнителя перестанет действовать. Новая ссылка на задание уйдёт за день
            до новой даты, а если это время уже прошло — в ближайшие 5 минут.
          </p>
        </form>
      </Dialog>

      <Dialog
        open={executorTarget !== null}
        title="Исполнитель уборки"
        onClose={() => {
          if (!formSaving) setExecutorTarget(null)
        }}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" disabled={formSaving} onClick={() => setExecutorTarget(null)}>
              Отмена
            </button>
            <button type="submit" form="executor-form" className="btn-primary flex-1" disabled={formSaving}>
              {formSaving ? 'Сохраняем…' : 'Сохранить'}
            </button>
          </>
        }
      >
        <p className="mb-3 text-sm text-slate-500">
          Уборка: <span className="font-medium text-slate-700">{executorTarget?.date_label}</span>
        </p>
        <form id="executor-form" onSubmit={submitExecutor} noValidate>
          <label className="label" htmlFor="executor-select">
            Исполнитель
          </label>
          <select
            id="executor-select"
            className="input"
            value={formExecutor}
            onChange={(event) => setFormExecutor(event.target.value)}
          >
            <option value="">Без исполнителя</option>
            {activeExecutors.map((executor) => (
              <option key={executor.id} value={String(executor.id)}>
                {executor.name}
              </option>
            ))}
          </select>
          <FieldError message={formError} />
          <p className="mt-1.5 text-xs leading-relaxed text-slate-500">
            Выбранный исполнитель получит сообщение с местом, датой, временем и чек-листом. Прежний
            исполнитель, если уже знал об уборке, получит уведомление о замене.
          </p>
        </form>
      </Dialog>

      <ConfirmDialog
        open={cancelTarget !== null}
        title="Отменить уборку?"
        message={
          <>
            Уборка <span className="font-semibold text-slate-800">{cancelTarget?.date_label}</span> будет
            отменена. Если напоминание уже ушло, получатели узнают об отмене.
          </>
        }
        confirmLabel="Да"
        cancelLabel="Отмена"
        danger
        isPending={formSaving}
        onCancel={() => setCancelTarget(null)}
        onConfirm={() => void confirmCancel()}
      />

      <ConfirmDialog
        open={stopTarget !== null}
        title="Остановить повтор?"
        message="Новые уборки по этому повтору больше не будут создаваться. Уже созданные уборки останутся в расписании и не отменятся — отменить их можно по одной."
        confirmLabel="Да"
        cancelLabel="Отмена"
        isPending={stopPending}
        onCancel={() => setStopTarget(null)}
        onConfirm={() => void confirmStop()}
      />
    </PageShell>
  )
}
