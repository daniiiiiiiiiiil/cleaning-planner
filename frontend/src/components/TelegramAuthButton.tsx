import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { PublicConfig } from '../lib/types'
import { FieldError } from './ui'

type TelegramPayload = { init_data?: string; widget?: Record<string, unknown> }

interface Props {
  busy?: boolean
  onAuth: (payload: TelegramPayload) => void | Promise<void>
}

interface TelegramNamespace {
  WebApp?: { initData?: string; ready?: () => void; expand?: () => void }
  Login?: {
    auth?: (
      options: { bot_id: number; request_access?: string },
      callback: (user: Record<string, unknown> | false) => void,
    ) => void
  }
}

declare global {
  interface Window {
    Telegram?: TelegramNamespace
    __officeTgAuth?: (user: Record<string, unknown>) => void
  }
}

export function TelegramAuthButton({ busy = false, onAuth }: Props) {
  const configQuery = useQuery({
    queryKey: ['public-config'],
    queryFn: () => api<PublicConfig>('/config/public'),
    staleTime: 5 * 60 * 1000,
  })
  const [loginReady, setLoginReady] = useState(false)
  const [fallback, setFallback] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fallbackRef = useRef<HTMLDivElement | null>(null)
  const config = configQuery.data

  // В Telegram Mini App initData уже доступен — скрипт виджета не нужен.
  const webApp = typeof window !== 'undefined' ? window.Telegram?.WebApp : undefined
  const initData = typeof webApp?.initData === 'string' ? webApp.initData.trim() : ''

  useEffect(() => {
    if (initData) return
    if (window.Telegram?.Login?.auth) {
      setLoginReady(true)
      return
    }
    const script = document.createElement('script')
    script.src = 'https://telegram.org/js/telegram-widget.js?22'
    script.async = true
    script.onload = () => {
      if (window.Telegram?.Login?.auth) setLoginReady(true)
    }
    document.head.appendChild(script)
    const interval = window.setInterval(() => {
      if (window.Telegram?.Login?.auth) {
        setLoginReady(true)
        window.clearInterval(interval)
      }
    }, 400)
    const timeout = window.setTimeout(() => {
      window.clearInterval(interval)
      if (!window.Telegram?.Login?.auth) setFallback(true)
    }, 5000)
    return () => {
      window.clearInterval(interval)
      window.clearTimeout(timeout)
    }
  }, [initData])

  // Официальный виджет как запасной вариант, если JS-интерфейс недоступен.
  useEffect(() => {
    if (!fallback || !config?.telegram_bot_username) return
    window.__officeTgAuth = (user) => {
      void onAuth({ widget: user })
    }
    const container = fallbackRef.current
    if (!container) return
    container.innerHTML = ''
    const script = document.createElement('script')
    script.async = true
    script.src = 'https://telegram.org/js/telegram-widget.js?22'
    script.setAttribute('data-telegram-login', config.telegram_bot_username)
    script.setAttribute('data-size', 'large')
    script.setAttribute('data-radius', '16')
    script.setAttribute('data-request-access', 'write')
    script.setAttribute('data-onauth', 'window.__officeTgAuth(user)')
    container.appendChild(script)
  }, [fallback, config?.telegram_bot_username, onAuth])

  async function handleClick() {
    setError(null)
    try {
      if (initData) {
        await onAuth({ init_data: initData })
        return
      }
      if (window.Telegram?.Login?.auth && config?.telegram_bot_id) {
        window.Telegram.Login.auth(
          { bot_id: config.telegram_bot_id, request_access: 'write' },
          (user) => {
            if (user) void onAuth({ widget: user })
          },
        )
        return
      }
      setError('Вход через Telegram сейчас недоступен. Попробуйте обновить страницу.')
    } catch {
      setError('Вход через Telegram сейчас недоступен. Попробуйте обновить страницу.')
    }
  }

  if (!config) return <div className="h-[52px] animate-pulse rounded-2xl bg-slate-200" aria-hidden="true" />

  if (fallback && !initData) {
    return (
      <div>
        <div ref={fallbackRef} className="flex min-h-[52px] justify-center [&>iframe]:max-w-full" />
        <p className="mt-2 text-center text-xs text-slate-500">Вход через Telegram</p>
      </div>
    )
  }

  return (
    <div>
      <button
        type="button"
        className="btn-primary w-full py-3.5 text-base"
        disabled={busy || !config.telegram_bot_username}
        onClick={handleClick}
      >
        Войти через Telegram
      </button>
      {!config.telegram_bot_username && (
        <p className="mt-2 text-center text-xs text-slate-500">Вход через Telegram не настроен.</p>
      )}
      {!initData && !loginReady && config.telegram_bot_username && !fallback && (
        <p className="mt-2 text-center text-xs text-slate-400">Загружаем Telegram…</p>
      )}
      <FieldError message={error} />
    </div>
  )
}
