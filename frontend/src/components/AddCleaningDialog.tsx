import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import { addDaysIso } from '../lib/dates'
import type { ExecutorsResponse, ScheduleOverview } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from './Toast'
import { Dialog, FieldError, Spinner } from './ui'

interface AddCleaningDialogProps {
  date: string | null
  onClose: () => void
}

export function AddCleaningDialog({ date, onClose }: AddCleaningDialogProps) {
  const queryClient = useQueryClient()
  const toast = useToast()
  const handleError = useMutationError()
  const [formDate, setFormDate] = useState(date ?? '')
  const [executorId, setExecutorId] = useState('')
  const [startTime, setStartTime] = useState('09:00')
  const [place, setPlace] = useState('Офис')
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const scheduleQuery = useQuery<ScheduleOverview>({
    queryKey: ['schedule'],
    queryFn: () => api<ScheduleOverview>('/schedule'),
    enabled: date !== null,
    refetchInterval: date !== null ? 5000 : false,
  })
  const executorsQuery = useQuery<ExecutorsResponse>({
    queryKey: ['executors'],
    queryFn: () => api<ExecutorsResponse>('/executors'),
    enabled: date !== null,
  })
  const schedule = scheduleQuery.data
  const activeExecutors = (executorsQuery.data?.items ?? []).filter((item) => !item.is_revoked)

  useEffect(() => {
    if (date === null) return
    setFormDate(date)
    setExecutorId('')
    setStartTime('09:00')
    setPlace('Офис')
    setError(null)
    // Сбрасываем поля только при новом открытии/смене выбранной даты.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (saving || !schedule) return
    setError(null)
    if (!formDate) return setError('Дата уборки: укажите дату')
    if (!startTime) return setError('Время начала: укажите время')
    if (!place.trim()) return setError('Место: укажите место')
    setSaving(true)
    try {
      await api('/schedule/one-off', {
        method: 'POST',
        body: {
          date: formDate,
          executor_id: executorId ? Number(executorId) : null,
          start_time: startTime,
          place,
        },
      })
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['calendar'] }),
        queryClient.invalidateQueries({ queryKey: ['day'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
        queryClient.invalidateQueries({ queryKey: ['schedule'] }),
      ])
      toast.push('Уборка назначена', 'success')
      onClose()
    } catch (caught) {
      if (caught instanceof ApiError && (caught.status === 422 || caught.status === 409)) {
        setError(caught.message)
      } else {
        handleError(caught)
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog
      open={date !== null}
      title="Создать уборку"
      onClose={() => {
        if (!saving) onClose()
      }}
      footer={
        <>
          <button type="button" className="btn-secondary flex-1" disabled={saving} onClick={onClose}>
            Отмена
          </button>
          <button type="submit" form="calendar-add-cleaning" className="btn-primary flex-1" disabled={saving || !schedule}>
            {saving ? 'Сохраняем…' : 'Сохранить'}
          </button>
        </>
      }
    >
      {scheduleQuery.isLoading && <Spinner />}
      {scheduleQuery.isError && (
        <FieldError
          message={scheduleQuery.error instanceof ApiError ? scheduleQuery.error.message : 'Не удалось загрузить расписание.'}
        />
      )}
      {schedule && (
        <form id="calendar-add-cleaning" onSubmit={submit} noValidate>
          <label className="label" htmlFor="add-date">
            Дата уборки
          </label>
          <input
            id="add-date"
            type="date"
            className="input"
            min={schedule.today}
            max={addDaysIso(schedule.today, 366)}
            value={formDate}
            onChange={(event) => setFormDate(event.target.value)}
          />
          <label className="label mt-4" htmlFor="add-executor">
            Исполнитель
          </label>
          <select
            id="add-executor"
            className="input"
            value={executorId}
            onChange={(event) => setExecutorId(event.target.value)}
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
                value={startTime}
                onChange={(event) => setStartTime(event.target.value)}
              />
            </div>
            <div>
              <label className="label" htmlFor="add-place">
                Место
              </label>
              <input
                id="add-place"
                className="input"
                value={place}
                maxLength={200}
                onChange={(event) => setPlace(event.target.value)}
              />
            </div>
          </div>
          <FieldError message={error} />
          <p className="mt-2 text-xs leading-relaxed text-slate-500">
            Для всех исполнителей действует один общий шаблон уборки. На одну дату можно назначить
            только одну уборку — если дата уже занята, система покажет это при сохранении.
          </p>
        </form>
      )}
    </Dialog>
  )
}
