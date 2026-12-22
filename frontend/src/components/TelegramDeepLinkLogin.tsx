import { useEffect, useRef, useState } from 'react'
import { ApiError, api } from '../lib/api'
import type {
  Me,
  TelegramLoginLinkResponse,
  TelegramLoginPollResponse,
} from '../lib/types'
import { useToast } from './Toast'
import { FieldError } from './ui'

interface Props {
  inviteToken?: string
  onAuthenticated: (user: Me) => void
  onRegistrationRequired: (registrationToken: string) => void
  onAccessDenied: (message: string) => void
  onInviteExpired?: (message: string) => void
}

const LOGIN_EXPIRED =
  'Ссылка для входа истекла. Получите новую на сайте.'

function formatRemaining(seconds: number): string {
  const safe = Math.max(0, seconds)
  const mm = Math.floor(safe / 60)
  const ss = safe % 60
  return `${mm < 10 ? '0' : ''}${mm}:${ss < 10 ? '0' : ''}${ss}`
}

/**
 * Вход через глубокую ссылку в бота. Не использует Telegram Login Widget,
 * iframe и какие-либо внешние скрипты Telegram: сайт получает одноразовую ссылку
 * со своего API, открывает её в Telegram, а затем опрашивает статус.
 */
export function TelegramDeepLinkLogin({
  inviteToken,
  onAuthenticated,
  onRegistrationRequired,
  onAccessDenied,
  onInviteExpired,
}: Props) {
  const toast = useToast()
  const [starting, setStarting] = useState(false)
  const [request, setRequest] = useState<TelegramLoginLinkResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const callbacks = useRef({ onAuthenticated, onRegistrationRequired, onAccessDenied, onInviteExpired })
  callbacks.current = { onAuthenticated, onRegistrationRequired, onAccessDenied, onInviteExpired }

  async function cancelRequest(token: string) {
    try {
      await api(`/auth/login-link/${encodeURIComponent(token)}/cancel`, { method: 'POST' })
    } catch {
      // отмена — вспомогательное действие; ошибку сети пользователю не показываем
    }
  }

  async function start() {
    if (starting || request) return
    setStarting(true)
    setError(null)
    try {
      const link = await api<TelegramLoginLinkResponse>('/auth/login-link', {
        method: 'POST',
        body: { invite_token: inviteToken ?? null },
      })
      setRequest(link)
      setNowMs(Date.now())
      // Пытаемся сразу открыть Telegram. Если браузер заблокировал окно,
      // пользователь нажмёт такую же кнопку в карточке ожидания.
      try {
        window.open(link.url, '_blank', 'noopener,noreferrer')
      } catch {
        // окно откроется по кнопке ниже
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else if (inviteToken && err.status === 410) {
          callbacks.current.onInviteExpired?.(err.message)
        } else {
          setError(err.message)
        }
      } else {
        toast.push('Нет связи, изменение не сохранено', 'error')
      }
    } finally {
      setStarting(false)
    }
  }

  async function cancel() {
    const token = request?.token
    setRequest(null)
    setError(null)
    if (token) await cancelRequest(token)
  }

  const token = request?.token
  useEffect(() => {
    if (!request) return
    const requestToken = request.token
    const expiresMs = Date.parse(request.expires_at)
    const interval = Math.max(1000, request.poll_interval_ms || 2000)
    let stopped = false
    let timer: number | undefined

    async function poll() {
      if (stopped) return
      if (Date.now() >= expiresMs) {
        stopped = true
        setRequest(null)
        setError(LOGIN_EXPIRED)
        await cancelRequest(requestToken)
        return
      }
      try {
        const result = await api<TelegramLoginPollResponse>(
          `/auth/login-link/${encodeURIComponent(requestToken)}`,
        )
        if (stopped) return
        if (result.status === 'authenticated') {
          stopped = true
          setRequest(null)
          callbacks.current.onAuthenticated(result.user)
          return
        }
        if (result.status === 'registration_required') {
          stopped = true
          setRequest(null)
          callbacks.current.onRegistrationRequired(result.registration_token)
          return
        }
      } catch (err) {
        if (stopped) return
        if (err instanceof ApiError) {
          if (err.status === 403) {
            stopped = true
            setRequest(null)
            callbacks.current.onAccessDenied(err.message)
            return
          }
          if (err.status >= 400 && err.status < 500) {
            stopped = true
            setRequest(null)
            setError(err.message)
            return
          }
          // 5xx и сетевые ошибки: продолжаем опрос до истечения ссылки.
        }
      }
      if (!stopped) timer = window.setTimeout(() => void poll(), interval)
    }

    timer = window.setTimeout(() => void poll(), interval)
    return () => {
      stopped = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [token])

  useEffect(() => {
    if (!request) return
    const id = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [token])

  if (request) {
    const expiresMs = Date.parse(request.expires_at)
    const remaining = Math.max(0, Math.ceil((expiresMs - nowMs) / 1000))
    return (
      <div className="rounded-2xl border border-brand-100 bg-brand-50/70 p-4">
        <p className="text-base font-bold text-slate-900">Подтвердите вход в Telegram</p>
        <p className="mt-1.5 text-sm leading-relaxed text-slate-600">
          Мы открыли чат с ботом «Офис-бот». Нажмите в нём кнопку <span className="font-semibold">Start</span>{' '}
          — как только бот подтвердит вход, эта страница обновится сама.
        </p>
        <a
          href={request.url}
          target="_blank"
          rel="noopener noreferrer"
          className="btn-primary mt-3 w-full py-3"
        >
          Открыть Telegram
        </a>
        <a
          href={request.tg_url}
          className="btn-secondary mt-2 w-full py-2.5 text-xs"
        >
          Открыть в приложении Telegram
        </a>
        <p className="mt-2 text-center text-xs text-slate-500">
          Одноразовая ссылка действует ещё {formatRemaining(remaining)}.
          {remaining === 0 ? ' Получите новую ссылку.' : ''}
        </p>
        <button
          type="button"
          className="btn-ghost mt-1 w-full text-slate-500"
          onClick={() => void cancel()}
        >
          Отмена
        </button>
      </div>
    )
  }

  return (
    <div>
      <button
        type="button"
        className="btn-primary w-full py-3.5 text-base"
        disabled={starting}
        onClick={() => void start()}
      >
        {starting ? 'Получаем ссылку…' : 'Войти через Telegram'}
      </button>
      <FieldError message={error} />
      {error && (
        <button type="button" className="btn-ghost mt-1 w-full text-sm" onClick={() => void start()}>
          Получить новую ссылку
        </button>
      )}
      <p className="mt-2 text-center text-xs leading-relaxed text-slate-500">
        Откроется бот «Офис-бот». Нажмите в нём Start — без пароля и без ввода кода.
      </p>
    </div>
  )
}
