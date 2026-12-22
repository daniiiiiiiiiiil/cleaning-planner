import { useState } from 'react'
import type { FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import { useMeQuery } from '../lib/queries'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { Dialog, FieldError, PageShell, Spinner } from '../components/ui'
import { CheckIcon, ShieldIcon } from '../components/Icons'

export function ProfilePage() {
  const meQuery = useMeQuery()
  const me = meQuery.data
  const queryClient = useQueryClient()
  const toast = useToast()
  const navigate = useNavigate()
  const handleError = useMutationError()
  const [nameOpen, setNameOpen] = useState(false)
  const [fullName, setFullName] = useState('')
  const [nameError, setNameError] = useState<string | null>(null)
  const [savingName, setSavingName] = useState(false)
  const [connecting, setConnecting] = useState(false)
  const [loggingOut, setLoggingOut] = useState(false)

  if (!me) {
    return (
      <PageShell title="Профиль">
        <Spinner />
      </PageShell>
    )
  }

  const showPeople = me.has_any_special === true || me.roles.length > 0 || me.is_system_admin

  function openNameDialog() {
    if (!me) return
    setFullName(me.full_name)
    setNameError(null)
    setNameOpen(true)
  }

  async function submitName(event: FormEvent) {
    event.preventDefault()
    if (!me || savingName) return
    setSavingName(true)
    setNameError(null)
    try {
      await api(`/users/${me.id}/name`, {
        method: 'PATCH',
        body: { full_name: fullName, version: me.version },
      })
      await queryClient.invalidateQueries()
      setNameOpen(false)
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else if (error.status === 409) {
          setNameOpen(false)
          handleError(error)
        } else {
          setNameError(error.message)
        }
      } else {
        handleError(error)
      }
    } finally {
      setSavingName(false)
    }
  }

  async function connectBot() {
    if (connecting) return
    setConnecting(true)
    try {
      const result = await api<{ url: string }>('/auth/connect-bot', { method: 'POST' })
      window.open(result.url, '_blank')
    } catch (error) {
      handleError(error)
    } finally {
      setConnecting(false)
    }
  }

  async function logout() {
    if (loggingOut) return
    setLoggingOut(true)
    try {
      await api('/auth/logout', { method: 'POST' })
      queryClient.clear()
      navigate('/')
    } catch (error) {
      handleError(error)
    } finally {
      setLoggingOut(false)
    }
  }

  return (
    <PageShell title="Профиль">
      <section className="card p-5">
        <div className="flex items-start gap-4">
          <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-brand-100 text-xl font-black text-brand-800">
            {me.full_name.slice(0, 1).toUpperCase()}
          </div>
          <div className="min-w-0">
            <p className="text-xl font-bold leading-tight break-words text-slate-900">{me.full_name}</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              <span className="chip bg-slate-100 text-slate-700">Сотрудник</span>
              {me.role_labels.map((label) => (
                <span key={label} className="chip bg-brand-50 text-brand-800">
                  {label}
                </span>
              ))}
              {me.is_system_admin && (
                <span className="chip bg-violet-50 text-violet-700">Системный администратор</span>
              )}
            </div>
            {me.telegram_username && (
              <p className="mt-2 text-sm text-slate-500">@{me.telegram_username}</p>
            )}
          </div>
        </div>

        <div className="mt-5 grid gap-2">
          <button type="button" className="btn-secondary w-full" onClick={openNameDialog}>
            Изменить имя
          </button>
          {me.bot_connected ? (
            <div className="flex items-center gap-2 rounded-2xl bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-800">
              <CheckIcon className="h-4 w-4" />
              Бот подключён — напоминания приходят в Telegram
            </div>
          ) : (
            <button type="button" className="btn-primary w-full" onClick={() => void connectBot()} disabled={connecting}>
              {connecting ? 'Готовим ссылку…' : 'Подключить бота'}
            </button>
          )}
        </div>
        {!me.bot_connected && (
          <p className="mt-2 text-xs leading-relaxed text-slate-500">
            Пока бот не подключён, напоминания и сообщения об уборке не приходят. Нажмите кнопку и
            отправьте боту команду Start.
          </p>
        )}
      </section>

      <div className="mt-4 grid gap-2">
        {showPeople && (
          <Link to="/people" className="btn-secondary w-full justify-between">
            <span className="flex items-center gap-2">
              <ShieldIcon className="h-4 w-4" />
              Люди
            </span>
            <span aria-hidden="true">›</span>
          </Link>
        )}
        {me.is_system_admin && (
          <Link to="/system" className="btn-secondary w-full justify-between">
            <span>Состояние системы</span>
            <span aria-hidden="true">›</span>
          </Link>
        )}
        <button type="button" className="btn-ghost w-full text-rose-600" onClick={() => void logout()} disabled={loggingOut}>
          {loggingOut ? 'Выходим…' : 'Выйти'}
        </button>
      </div>

      <Dialog
        open={nameOpen}
        title="Изменить имя"
        onClose={() => {
          if (!savingName) setNameOpen(false)
        }}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" disabled={savingName} onClick={() => setNameOpen(false)}>
              Отмена
            </button>
            <button type="submit" form="profile-name-form" className="btn-primary flex-1" disabled={savingName}>
              {savingName ? 'Сохраняем…' : 'Сохранить'}
            </button>
          </>
        }
      >
        <form id="profile-name-form" onSubmit={submitName} noValidate>
          <label className="label" htmlFor="profile-name">
            Имя
          </label>
          <input
            id="profile-name"
            className="input"
            value={fullName}
            onChange={(event) => {
              setFullName(event.target.value)
              if (nameError) setNameError(null)
            }}
            autoFocus
          />
          <FieldError message={nameError} />
          <p className="mt-1.5 text-xs text-slate-500">От 2 до 60 символов, без повторов среди людей.</p>
        </form>
      </Dialog>
    </PageShell>
  )
}
