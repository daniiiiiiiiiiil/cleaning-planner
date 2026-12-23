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

  async function handleTelegram(payload: { init_data?: string; bot_secret?: string }) {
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
              Войти может тот, кто уже зарегистрирован в боте. Новая регистрация — только по ссылке-приглашению в боте.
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
