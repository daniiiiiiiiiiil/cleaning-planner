import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import { addDaysIso, weekdayLabel, weekdayShort, WEEKDAYS_SHORT } from '../lib/dates'
import type { CleaningSummary, ExecutorsResponse, ScheduleOverview } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { ConfirmDialog, Dialog, ErrorCard, FieldError, PageShell, Spinner, StatusChip } from '../components/ui'
import { ClockIcon, PlusIcon, UserIcon } from '../components/Icons'

function sameDays(a: number[], b: number[]): boolean {
  return JSON.stringify([...a].sort((x, y) => x - y)) === JSON.stringify([...b].sort((x, y) => x - y))
}

export function SchedulePage() {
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

  const [weekdays, setWeekdays] = useState<number[]>([])
  const [defaultExec, setDefaultExec] = useState('')
  const [savingRepeat, setSavingRepeat] = useState(false)
  const [stopOpen, setStopOpen] = useState(false)
  const [stopPending, setStopPending] = useState(false)

  const [addOpen, setAddOpen] = useState(false)
  const [moveTarget, setMoveTarget] = useState<CleaningSummary | null>(null)
  const [executorTarget, setExecutorTarget] = useState<CleaningSummary | null>(null)
  const [cancelTarget, setCancelTarget] = useState<CleaningSummary | null>(null)
  const [formDate, setFormDate] = useState('')
  const [formExecutor, setFormExecutor] = useState('')
  const [formError, setFormError] = useState<string | null>(null)
  const [formSaving, setFormSaving] = useState(false)
  const [cancelPending, setCancelPending] = useState(false)

  useEffect(() => {
    if (!schedule) return
    setWeekdays([...schedule.repeat.weekdays].sort((a, b) => a - b))
    setDefaultExec(schedule.repeat.default_executor_id ? String(schedule.repeat.default_executor_id) : '')
  }, [schedule?.repeat.version])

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
  const dirty =
    !schedule.repeat.active ||
    !sameDays(weekdays, schedule.repeat.weekdays) ||
    defaultExec !== (schedule.repeat.default_executor_id ? String(schedule.repeat.default_executor_id) : '')

  function toggleDay(day: number) {
    if (savingRepeat) return
    setWeekdays((current) =>
      current.includes(day) ? current.filter((item) => item !== day) : [...current, day].sort((a, b) => a - b),
    )
  }

  async function saveRepeat() {
    if (!schedule || savingRepeat) return
    if (weekdays.length === 0) {
      toast.push('Дни недели: выберите хотя бы один день', 'error')
      return
    }
    setSavingRepeat(true)
    try {
      const data = await api<ScheduleOverview>('/schedule/repeat', {
        method: 'PATCH',
        body: {
          weekdays: [...weekdays].sort((a, b) => a - b),
          default_executor_id: defaultExec ? Number(defaultExec) : null,
          version: schedule.repeat.version,
        },
      })
      queryClient.setQueryData(['schedule'], data)
      void queryClient.invalidateQueries({
        predicate: (query) => query.queryKey[0] === 'dashboard',
      })
      void queryClient.invalidateQueries({ queryKey: ['executors'] })
      toast.push('Повтор сохранён', 'success')
    } catch (error) {
      handleError(error)
    } finally {
      setSavingRepeat(false)
    }
  }

  async function confirmStop() {
    if (!schedule || stopPending) return
    setStopPending(true)
    try {
      const data = await api<ScheduleOverview>('/schedule/repeat/stop', {
        method: 'POST',
        body: { version: schedule.repeat.version },
      })
      queryClient.setQueryData(['schedule'], data)
      void queryClient.invalidateQueries({ predicate: (query) => query.queryKey[0] === 'dashboard' })
      setStopOpen(false)
      toast.push('Повтор остановлен', 'success')
    } catch (error) {
      setStopOpen(false)
      handleError(error)
    } finally {
      setStopPending(false)
    }
  }

  function openAdd() {
    setFormDate(addDaysIso(schedule!.today, 1))
    setFormExecutor('')
    setFormError(null)
    setAddOpen(true)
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

  async function refreshAfterMutation() {
    await queryClient.invalidateQueries({ queryKey: ['schedule'] })
    void queryClient.invalidateQueries({
      predicate: (query) =>
        query.queryKey[0] === 'dashboard' ||
        query.queryKey[0] === 'history' ||
        query.queryKey[0] === 'cleaning' ||
        query.queryKey[0] === 'day',
    })
  }

  async function submitAdd(event: FormEvent) {
    event.preventDefault()
    if (!schedule || formSaving) return
    setFormError(null)
    if (!formDate) {
      setFormError('Дата уборки: укажите дату')
      return
    }
    setFormSaving(true)
    try {
      await api('/schedule/one-off', {
        method: 'POST',
        body: { date: formDate, executor_id: formExecutor ? Number(formExecutor) : null },
      })
      setAddOpen(false)
      await refreshAfterMutation()
      toast.push('Уборка назначена', 'success')
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) {
        setFormError(error.message)
      } else {
        if (error instanceof ApiError && error.status === 409) setAddOpen(false)
        handleError(error)
      }
    } finally {
      setFormSaving(false)
    }
  }

  async function submitMove(event: FormEvent) {
    event.preventDefault()
    if (!moveTarget || formSaving) return
    setFormError(null)
    if (!formDate) {
      setFormError('Дата уборки: укажите дату')
      return
    }
    setFormSaving(true)
    try {
      await api(`/cleanings/${moveTarget.id}/move`, {
        method: 'POST',
        body: { date: formDate, version: moveTarget.version },
      })
      setMoveTarget(null)
      await refreshAfterMutation()
      toast.push('Уборка перенесена', 'success')
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) {
        setFormError(error.message)
      } else {
        if (error instanceof ApiError && error.status === 409) setMoveTarget(null)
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
      await refreshAfterMutation()
      toast.push('Исполнитель изменён', 'success')
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) {
        setFormError(error.message)
      } else {
        if (error instanceof ApiError && error.status === 409) setExecutorTarget(null)
        handleError(error)
      }
    } finally {
      setFormSaving(false)
    }
  }

  async function confirmCancel() {
    if (!cancelTarget || cancelPending) return
    setCancelPending(true)
    try {
      await api(`/cleanings/${cancelTarget.id}/cancel`, {
        method: 'POST',
        body: { version: cancelTarget.version },
      })
      setCancelTarget(null)
      await refreshAfterMutation()
      toast.push('Уборка отменена', 'success')
    } catch (error) {
      setCancelTarget(null)
      handleError(error)
    } finally {
      setCancelPending(false)
    }
  }

  const noActiveExecutors = !executorsQuery.isLoading && activeExecutors.length === 0

  return (
    <PageShell
      title="Расписание"
      backFallback="/"
      right={
        <Link to="/schedule/reminder" className="btn-secondary btn-sm">
          <ClockIcon className="h-4 w-4" />
          Напоминание
        </Link>
      }
    >
      <section className="card p-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="section-title">Повтор по дням недели</h2>
            <p className="mt-1 text-xs leading-relaxed text-slate-500">
              Уборки создаются на 56 дней вперёд, первый день — завтра. Новые даты добавляются ежедневно.
            </p>
          </div>
          <span
            className={
              'chip shrink-0 ' + (schedule.repeat.active ? 'bg-brand-100 text-brand-800' : 'bg-slate-100 text-slate-500')
            }
          >
            {schedule.repeat.active ? 'Включён' : 'Выключен'}
          </span>
        </div>

        <div className="mt-4 flex flex-wrap gap-2" role="group" aria-label="Дни недели">
          {WEEKDAYS_SHORT.map((label, index) => {
            const active = weekdays.includes(index)
            return (
              <button
                key={label}
                type="button"
                aria-pressed={active}
                disabled={savingRepeat}
                onClick={() => toggleDay(index)}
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

        <label className="label mt-5" htmlFor="repeat-default-executor">
          Исполнитель по умолчанию
        </label>
        <select
          id="repeat-default-executor"
          className="input"
          value={defaultExec}
          disabled={savingRepeat}
          onChange={(event) => setDefaultExec(event.target.value)}
        >
          <option value="">Без исполнителя</option>
          {activeExecutors.map((executor) => (
            <option key={executor.id} value={String(executor.id)}>
              {executor.name}
            </option>
          ))}
        </select>
        {noActiveExecutors && (
          <p className="mt-1.5 text-xs text-slate-500">
            Зарегистрированных исполнителей пока нет.{' '}
            <Link to="/executors" className="font-semibold text-brand-700">
              Добавить исполнителя
            </Link>
          </p>
        )}

        <div className="mt-4 flex flex-wrap gap-2">
          <button
            type="button"
            className="btn-primary flex-1"
            disabled={savingRepeat || !dirty}
            onClick={() => void saveRepeat()}
          >
            {savingRepeat ? 'Сохраняем…' : 'Сохранить повтор'}
          </button>
          {schedule.repeat.active && (
            <button
              type="button"
              className="btn-ghost text-rose-600"
              disabled={savingRepeat}
              onClick={() => setStopOpen(true)}
            >
              Остановить повтор
            </button>
          )}
        </div>
        <p className="mt-3 text-xs leading-relaxed text-slate-500">
          Смена набора дней удаляет уборки только выпавших дней и создаёт новые. Сегодняшняя уборка и
          перенесённые вручную остаются. Занятые и отменённые даты повтор пропускает.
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
            Добавьте дату или сохраните повтор по дням недели — уборки появятся здесь.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {schedule.cleanings.map((cleaning) => (
            <article key={cleaning.id} className="card p-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-xl font-bold leading-none text-slate-900">{cleaning.date_label}</p>
                  <p className="mt-1.5 text-xs text-slate-500">{weekdayLabel(cleaning.date)}</p>
                </div>
                <StatusChip status={cleaning.status} label={cleaning.status_label} />
              </div>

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
                    onClick={() => setCancelTarget(cleaning)}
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
        title="Добавить дату"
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
            onChange={(event) => {
              setFormDate(event.target.value)
              if (formError) setFormError(null)
            }}
          />
          <FieldError message={formError} />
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
          <p className="mt-1.5 text-xs leading-relaxed text-slate-500">
            Без исполнителя уборка создаётся, но помечается «Исполнитель не назначен». Исполнителя можно
            выбрать и позже, пока уборка запланирована.
          </p>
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
            onChange={(event) => {
              setFormDate(event.target.value)
              if (formError) setFormError(null)
            }}
          />
          <FieldError message={formError} />
          <p className="mt-1.5 text-xs leading-relaxed text-slate-500">
            Это останется та же уборка: второго напоминания не будет, а прежняя ссылка исполнителя
            перестанет действовать.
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
            onChange={(event) => {
              setFormExecutor(event.target.value)
              if (formError) setFormError(null)
            }}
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
            Сразу после ручного назначения выбранный исполнитель получит сообщение с датой уборки. Прежний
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
            отменена. Дата освободится, а если напоминание уже отправлено — получатели узнают об отмене.
          </>
        }
        confirmLabel="Да"
        cancelLabel="Отмена"
        danger
        isPending={cancelPending}
        onCancel={() => setCancelTarget(null)}
        onConfirm={() => void confirmCancel()}
      />

      <ConfirmDialog
        open={stopOpen}
        title="Остановить повтор?"
        message="Будут удалены из расписания и календаря все запланированные уборки повтора позже сегодняшней. Разовые и перенесённые вручную останутся. Если по удалённой уборке напоминание уже ушло, получатели узнают об отмене."
        confirmLabel="Да"
        cancelLabel="Отмена"
        danger
        isPending={stopPending}
        onCancel={() => setStopOpen(false)}
        onConfirm={() => void confirmStop()}
      />
    </PageShell>
  )
}
