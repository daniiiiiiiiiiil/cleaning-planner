import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import type { ReminderSettings, TemplateSummary, UsersResponse } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { ErrorCard, FieldError, PageShell, Spinner } from '../components/ui'

export function ReminderSettingsPanel({
  templateId,
  embedded = false,
}: {
  templateId?: number
  embedded?: boolean
} = {}) {
  const queryClient = useQueryClient()
  const toast = useToast()
  const handleError = useMutationError()
  const [selectedTemplateId, setSelectedTemplateId] = useState<number | null>(templateId ?? null)
  const [text, setText] = useState('')
  const [time, setTime] = useState('16:00')
  const [recipientsAll, setRecipientsAll] = useState(true)
  const [recipientIds, setRecipientIds] = useState<number[]>([])
  const [textError, setTextError] = useState<string | null>(null)
  const [timeError, setTimeError] = useState<string | null>(null)
  const [recipientsError, setRecipientsError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const templatesQuery = useQuery<{ items: TemplateSummary[] }>({
    queryKey: ['templates'],
    queryFn: () => api<{ items: TemplateSummary[] }>('/templates'),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })
  const templates = templatesQuery.data?.items ?? []
  useEffect(() => {
    if (templateId !== undefined) setSelectedTemplateId(templateId)
  }, [templateId])
  useEffect(() => {
    if (templateId === undefined && selectedTemplateId === null && templates.length > 0) {
      setSelectedTemplateId(templates[0].id)
    }
  }, [templates, selectedTemplateId, templateId])

  const usersQuery = useQuery<UsersResponse>({
    queryKey: ['users'],
    queryFn: () => api<UsersResponse>('/users'),
  })
  const activeUsers = (usersQuery.data?.users ?? []).filter((user) => user.is_enabled)

  const settingsQuery = useQuery<ReminderSettings>({
    queryKey: ['reminder-settings', selectedTemplateId],
    queryFn: () => api<ReminderSettings>(`/reminder-settings?template_id=${selectedTemplateId}`),
    enabled: selectedTemplateId !== null,
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })
  const settings = settingsQuery.data

  useEffect(() => {
    if (!settings) return
    setText(settings.text)
    setTime(settings.time)
    setRecipientsAll(settings.recipients_all)
    setRecipientIds(settings.recipient_ids)
    setTextError(null)
    setTimeError(null)
    setRecipientsError(null)
  }, [settings?.version, settings?.template_id])

  function toggleRecipient(userId: number) {
    setRecipientIds((current) =>
      current.includes(userId) ? current.filter((id) => id !== userId) : [...current, userId].sort((a, b) => a - b),
    )
    if (recipientsError) setRecipientsError(null)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!settings || saving) return
    setTextError(null)
    setTimeError(null)
    setRecipientsError(null)
    const trimmed = text.trim()
    if (trimmed.length < 10 || trimmed.length > 500) {
      setTextError('Текст напоминания: от 10 до 500 символов')
      return
    }
    if (!/^\d{2}:\d{2}$/.test(time)) {
      setTimeError('Время отправки: формат ЧЧ:ММ')
      return
    }
    if (!recipientsAll && recipientIds.length === 0) {
      setRecipientsError('Получатели: выберите хотя бы одного сотрудника')
      return
    }
    setSaving(true)
    try {
      const result = await api<ReminderSettings>('/reminder-settings', {
        method: 'PUT',
        body: {
          text: trimmed,
          time,
          version: settings.version,
          template_id: settings.template_id,
          recipients_all: recipientsAll,
          recipient_ids: recipientsAll ? [] : recipientIds,
        },
      })
      queryClient.setQueryData(['reminder-settings', selectedTemplateId], result)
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
          else if (error.message.startsWith('Получатели')) setRecipientsError(error.message)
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

  if (
    templatesQuery.isLoading ||
    selectedTemplateId === null ||
    settingsQuery.isLoading ||
    !settings
  ) {
    return embedded ? (
      <Spinner />
    ) : (
      <PageShell title="Настройки напоминания" backFallback="/schedule">
        <Spinner />
      </PageShell>
    )
  }
  if (templatesQuery.isError || settingsQuery.isError) {
    const errorCard = (
      <ErrorCard
        text={
          settingsQuery.error instanceof ApiError
            ? settingsQuery.error.message
            : 'Не удалось загрузить настройки напоминания.'
        }
      />
    )
    return embedded ? errorCard : (
      <PageShell title="Настройки напоминания" backFallback="/schedule">
        {errorCard}
      </PageShell>
    )
  }

  const content = (
    <>
      {templateId === undefined && (
        <section className="card mb-4 p-4">
          <label className="label" htmlFor="reminder-template">
            Шаблон уборки
          </label>
          <select
            id="reminder-template"
            className="input"
            value={String(selectedTemplateId)}
            disabled={saving}
            onChange={(event) => setSelectedTemplateId(Number(event.target.value))}
          >
            {templates.map((template) => (
              <option key={template.id} value={String(template.id)}>
                {template.name}
              </option>
            ))}
          </select>
        </section>
      )}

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

        <fieldset className="mt-5">
          <legend className="label">Получатели</legend>
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input
              type="radio"
              name="reminder-recipients"
              checked={recipientsAll}
              onChange={() => setRecipientsAll(true)}
            />
            Все сотрудники
          </label>
          <label className="mt-2 flex items-center gap-2 text-sm text-slate-700">
            <input
              type="radio"
              name="reminder-recipients"
              checked={!recipientsAll}
              onChange={() => setRecipientsAll(false)}
            />
            Выбранные люди
          </label>
          {!recipientsAll && (
            <div className="mt-3 max-h-64 overflow-auto rounded-xl border border-slate-200 p-3">
              {activeUsers.length === 0 ? (
                <p className="text-xs text-slate-500">Нет активных сотрудников.</p>
              ) : (
                activeUsers.map((user) => (
                  <label key={user.id} className="flex items-center gap-2 py-1 text-sm text-slate-700">
                    <input
                      type="checkbox"
                      checked={recipientIds.includes(user.id)}
                      onChange={() => toggleRecipient(user.id)}
                    />
                    {user.full_name}
                  </label>
                ))
              )}
            </div>
          )}
          <FieldError message={recipientsError} />
          <p className="mt-1.5 text-xs leading-relaxed text-slate-500">
            По умолчанию напоминания получают все активные сотрудники с подключённым ботом.
          </p>
        </fieldset>

        <button type="submit" className="btn-primary mt-5 w-full py-3.5" disabled={saving}>
          {saving ? 'Сохраняем…' : 'Сохранить'}
        </button>
      </form>

      <div className="mt-4 rounded-2xl border border-slate-200 bg-white/60 px-4 py-3 text-xs leading-relaxed text-slate-500">
        Новое время действует только на уборки этого шаблона, по которым напоминание ещё не отправлялось.
        Если текст не задавался, используется текст по умолчанию: «
        {settings.default_text ?? 'Уберите посуду со столов и личные вещи с пола'}».
      </div>
    </>
  )

  if (embedded) return content
  return (
    <PageShell
      title="Настройки напоминания"
      backFallback="/schedule"
      subtitle="Для каждого шаблона уборки свои текст, время отправки и получатели. За день до уборки сотрудники получают напоминание, а исполнитель — задание с персональной ссылкой."
    >
      {content}
    </PageShell>
  )
}

export function ReminderSettingsPage() {
  return <ReminderSettingsPanel />
}
