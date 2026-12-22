import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { ApiError, api } from '../lib/api'
import type { Me, TelegramAuthResult } from '../lib/types'
import { useToast } from '../components/Toast'
import { TelegramAuthButton } from '../components/TelegramAuthButton'
import { FieldError, Spinner } from '../components/ui'

function BrandMark() {
  return (
    <div className="flex items-center gap-3">
      <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-brand-700 text-xl font-black text-white shadow-card">
        О
      </div>
      <div>
        <p className="text-sm font-bold tracking-tight text-slate-900">Офис-бот</p>
        <p className="text-xs text-slate-500">уборка офиса</p>
      </div>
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

export function LoginPage() {
  const queryClient = useQueryClient()
  const toast = useToast()
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [accessDenied, setAccessDenied] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function handleTelegram(payload: { init_data?: string; widget?: Record<string, unknown> }) {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const result = await api<TelegramAuthResult>('/auth/telegram', {
        method: 'POST',
        body: { ...payload },
      })
      if (result.status === 'authenticated') {
        queryClient.setQueryData(['me'], result.user)
        navigate('/')
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 403 && err.message === 'Доступ только для сотрудников офиса') {
          setAccessDenied(err.message)
        } else if (err.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else {
          setError(err.message)
        }
      } else {
        toast.push('Нет связи, изменение не сохранено', 'error')
      }
    } finally {
      setBusy(false)
    }
  }

  if (accessDenied) return <CenteredMessage message={accessDenied} />

  return (
    <div className="min-h-screen bg-gradient-to-b from-brand-50 via-paper to-paper">
      <div className="mx-auto flex min-h-screen w-full max-w-md flex-col px-5 pb-8 pt-8">
        <BrandMark />
        <div className="flex flex-1 flex-col justify-center py-12">
          <p className="eyebrow">Офис-бот</p>
          <h1 className="mt-2 text-[34px] font-extrabold leading-[1.1] tracking-tight text-slate-900">
            Уборка офиса —<br />
            под контролем
          </h1>
          <p className="mt-3 text-[15px] leading-relaxed text-slate-600">
            Чек-лист дня, напоминания сотрудникам и история уборок в одном месте.
          </p>
          <div className="card mt-8 p-5">
            <p className="text-base font-semibold text-slate-900">Вход для сотрудников</p>
            <p className="mb-4 mt-1 text-sm leading-relaxed text-slate-500">
              Войти может тот, кто уже есть в списке людей, или тот, кто открыл действующее приглашение.
            </p>
            <TelegramAuthButton busy={busy} onAuth={handleTelegram} />
            <FieldError message={error} />
          </div>
        </div>
        <p className="text-center text-xs text-slate-400">
          Все даты и время — по часовому поясу компании.
        </p>
      </div>
    </div>
  )
}

export function InvitePage({ token }: { token: string }) {
  const queryClient = useQueryClient()
  const toast = useToast()
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [registrationToken, setRegistrationToken] = useState<string | null>(null)
  const [fullName, setFullName] = useState('')
  const [nameError, setNameError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [fatal, setFatal] = useState<string | null>(null)

  const inviteQuery = useQuery({
    queryKey: ['invite-check', token],
    queryFn: () => api<{ valid: boolean }>(`/public/invitations/${encodeURIComponent(token)}`),
    retry: false,
    staleTime: 0,
  })

  useEffect(() => {
    if (inviteQuery.error) {
      if (inviteQuery.error instanceof ApiError) setFatal(inviteQuery.error.message)
      else setFatal('Не удалось проверить приглашение. Попробуйте ещё раз.')
    }
  }, [inviteQuery.error])

  async function handleTelegram(payload: { init_data?: string; widget?: Record<string, unknown> }) {
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const result = await api<TelegramAuthResult>('/auth/telegram', {
        method: 'POST',
        body: { ...payload, invite_token: token },
      })
      if (result.status === 'authenticated') {
        queryClient.setQueryData(['me'], result.user)
        navigate('/')
      } else {
        setRegistrationToken(result.registration_token)
        setFullName('')
        setNameError(null)
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else if (err.status === 410) {
          setFatal(err.message)
        } else {
          setError(err.message)
        }
      } else {
        toast.push('Нет связи, изменение не сохранено', 'error')
      }
    } finally {
      setBusy(false)
    }
  }

  async function submitName(event: FormEvent) {
    event.preventDefault()
    if (busy || !registrationToken) return
    setBusy(true)
    setNameError(null)
    try {
      const result = await api<{ status: string; user: Me }>('/auth/register', {
        method: 'POST',
        body: { registration_token: registrationToken, full_name: fullName },
      })
      queryClient.setQueryData(['me'], result.user)
      navigate('/')
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else if (err.status === 410) {
          setFatal(err.message)
        } else {
          setNameError(err.message)
        }
      } else {
        toast.push('Нет связи, изменение не сохранено', 'error')
      }
    } finally {
      setBusy(false)
    }
  }

  if (fatal) return <CenteredMessage message={fatal} />
  if (inviteQuery.isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper">
        <Spinner />
      </div>
    )
  }
  if (inviteQuery.isError) {
    return (
      <CenteredMessage
        message={
          inviteQuery.error instanceof ApiError
            ? inviteQuery.error.message
            : 'Не удалось проверить приглашение. Попробуйте ещё раз.'
        }
      />
    )
  }

  return (
    <div className="min-h-screen bg-gradient-to-b from-brand-50 via-paper to-paper">
      <div className="mx-auto flex min-h-screen w-full max-w-md flex-col px-5 pb-8 pt-8">
        <BrandMark />
        <div className="flex flex-1 flex-col justify-center py-10">
          {!registrationToken ? (
            <>
              <p className="eyebrow">Приглашение</p>
              <h1 className="mt-2 text-[32px] font-extrabold leading-tight tracking-tight text-slate-900">
                Добро пожаловать<br />в команду
              </h1>
              <p className="mt-3 text-[15px] leading-relaxed text-slate-600">
                Войдите через Telegram, чтобы присоединиться к сотрудникам офиса. После входа нужно будет
                указать имя и фамилию одной строкой.
              </p>
              <div className="card mt-7 p-5">
                <TelegramAuthButton busy={busy} onAuth={handleTelegram} />
                <FieldError message={error} />
                {error && (
                  <button
                    type="button"
                    className="btn-ghost mt-2 w-full"
                    onClick={() => setError(null)}
                  >
                    Попробовать снова
                  </button>
                )}
              </div>
            </>
          ) : (
            <>
              <p className="eyebrow">Знакомство</p>
              <h1 className="mt-2 text-[32px] font-extrabold leading-tight tracking-tight text-slate-900">
                Как вас зовут?
              </h1>
              <p className="mt-3 text-[15px] leading-relaxed text-slate-600">
                Введите имя и фамилию одной строкой. Под этим именем вас будет видно в списке людей и в
                отметках уборки.
              </p>
              <form className="card mt-7 p-5" onSubmit={submitName} noValidate>
                <label className="label" htmlFor="full-name">
                  Имя и фамилия
                </label>
                <input
                  id="full-name"
                  className="input"
                  autoFocus
                  autoComplete="name"
                  value={fullName}
                  onChange={(event) => {
                    setFullName(event.target.value)
                    if (nameError) setNameError(null)
                  }}
                  placeholder="Например: Иван Петров"
                />
                <FieldError message={nameError} />
                <p className="mt-1.5 text-xs text-slate-500">От 2 до 60 символов, одной строкой.</p>
                <button type="submit" className="btn-primary mt-5 w-full py-3.5" disabled={busy}>
                  {busy ? 'Сохраняем…' : 'Продолжить'}
                </button>
                <button
                  type="button"
                  className="btn-ghost mt-2 w-full"
                  disabled={busy}
                  onClick={() => {
                    setRegistrationToken(null)
                    setNameError(null)
                  }}
                >
                  Назад
                </button>
              </form>
            </>
          )}
        </div>
        <p className="text-center text-xs text-slate-400">Приглашение одноразовое и действует 7 дней.</p>
      </div>
    </div>
  )
}
