import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import type { ReminderSettings } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { ErrorCard, FieldError, PageShell, Spinner } from '../components/ui'

export function ReminderSettingsPage() {
  const queryClient = useQueryClient()
  const toast = useToast()
  const handleError = useMutationError()
  const [text, setText] = useState('')
  const [time, setTime] = useState('16:00')
  const [textError, setTextError] = useState<string | null>(null)
  const [timeError, setTimeError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const settingsQuery = useQuery<ReminderSettings>({
    queryKey: ['reminder-settings'],
    queryFn: () => api<ReminderSettings>('/reminder-settings'),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })
  const settings = settingsQuery.data

  useEffect(() => {
    if (!settings) return
    setText(settings.text)
    setTime(settings.time)
    setTextError(null)
    setTimeError(null)
  }, [settings?.version])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!settings || saving) return
    setTextError(null)
    setTimeError(null)
    const trimmed = text.trim()
    if (trimmed.length < 10 || trimmed.length > 500) {
      setTextError('Текст напоминания: от 10 до 500 символов')
      return
    }
    if (!/^\d{2}:\d{2}$/.test(time)) {
      setTimeError('Время отправки: формат ЧЧ:ММ')
      return
    }
    setSaving(true)
    try {
      const result = await api<ReminderSettings>('/reminder-settings', {
        method: 'PUT',
        body: { text: trimmed, time, version: settings.version },
      })
      queryClient.setQueryData(['reminder-settings'], result)
      void queryClient.invalidateQueries({
        predicate: (query) =>
          query.queryKey[0] === 'schedule' || query.queryKey[0] === 'dashboard',
      })
      toast.push('Настройки напоминания сохранены', 'success')
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else if (error.status === 422) {
          if (error.message.startsWith('Текст напоминания')) setTextError(error.message)
          else if (error.message.startsWith('Время отправки')) setTimeError(error.message)
          else handleError(error)
        } else {
          handleError(error)
        }
      } else {
        handleError(error)
      }
    } finally {
      setSaving(false)
    }
  }

  if (settingsQuery.isLoading) {
    return (
      <PageShell title="Настройки напоминания" backFallback="/schedule">
        <Spinner />
      </PageShell>
    )
  }
  if (settingsQuery.isError || !settings) {
    return (
      <PageShell title="Настройки напоминания" backFallback="/schedule">
        <ErrorCard
          text={
            settingsQuery.error instanceof ApiError
              ? settingsQuery.error.message
              : 'Не удалось загрузить настройки напоминания.'
          }
        />
      </PageShell>
    )
  }

  return (
    <PageShell
      title="Настройки напоминания"
      backFallback="/schedule"
      subtitle="За день до уборки в это время сотрудники получают напоминание, а исполнитель — задание с персональной ссылкой."
    >
      <form className="card p-5" onSubmit={submit} noValidate>
        <label className="label" htmlFor="reminder-text">
          Текст напоминания
        </label>
        <textarea
          id="reminder-text"
          className="input min-h-[130px] resize-y"
          value={text}
          onChange={(event) => {
            setText(event.target.value)
            if (textError) setTextError(null)
          }}
          placeholder="Уберите посуду со столов и личные вещи с пола"
        />
        <div className="mt-1 flex items-start justify-between gap-2">
          <FieldError message={textError} />
          <span className="ml-auto shrink-0 text-xs text-slate-400">{text.length} / 500</span>
        </div>
        <p className="mt-1.5 text-xs leading-relaxed text-slate-500">
          От 10 до 500 символов. Этот текст добавляется к фразе «Завтра, 15 января, уборка офиса.».
        </p>

        <label className="label mt-5" htmlFor="reminder-time">
          Время отправки
        </label>
        <input
          id="reminder-time"
          type="time"
          className="input"
          value={time}
          onChange={(event) => {
            setTime(event.target.value)
            if (timeError) setTimeError(null)
          }}
        />
        <FieldError message={timeError} />
        <p className="mt-1.5 text-xs leading-relaxed text-slate-500">
          Формат ЧЧ:ММ. По умолчанию — 16:00. Если для завтрашней уборки это время уже прошло, напоминание
          уйдёт не позже чем через 5 минут после сохранения.
        </p>

        <button type="submit" className="btn-primary mt-5 w-full py-3.5" disabled={saving}>
          {saving ? 'Сохраняем…' : 'Сохранить'}
        </button>
      </form>

      <div className="mt-4 rounded-2xl border border-slate-200 bg-white/60 px-4 py-3 text-xs leading-relaxed text-slate-500">
        Новое время действует только на уборки, по которым напоминание ещё не отправлялось. Если время не
        менялось, используется текст по умолчанию: «{settings.default_text ?? 'Уберите посуду со столов и личные вещи с пола'}».
      </div>
    </PageShell>
  )
}
