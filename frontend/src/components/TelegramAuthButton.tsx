import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { PublicConfig } from '../lib/types'
import { FieldError } from './ui'

type TelegramPayload = { init_data?: string; bot_secret?: string }

interface Props {
  busy?: boolean
  onAuth: (payload: TelegramPayload) => void | Promise<void>
}

declare global {
  interface Window {
    Telegram?: { WebApp?: { initData?: string; ready?: () => void; expand?: () => void } }
  }
}

export function TelegramAuthButton({ busy = false, onAuth }: Props) {
  const configQuery = useQuery({
    queryKey: ['public-config'],
    queryFn: () => api<PublicConfig>('/config/public'),
    staleTime: 5 * 60 * 1000,
  })
  const [login, setLogin] = useState<{ secret: string; url: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const config = configQuery.data

  // В Telegram Mini App initData уже доступен — бот для входа не нужен.
  const initData = window.Telegram?.WebApp?.initData?.trim() ?? ''

  // Пока ждём подтверждения в боте, раз в 2 секунды спрашиваем сервер.
  useEffect(() => {
    if (!login) return
    let stopped = false
    let timer = 0
    async function check() {
      try {
        const { confirmed } = await api<{ confirmed: boolean }>('/auth/bot-login/status', {
          method: 'POST',
          body: { secret: login!.secret },
        })
        if (stopped) return
        if (confirmed) {
          setLogin(null)
          await onAuth({ bot_secret: login!.secret })
          return
        }
        timer = window.setTimeout(check, 2000)
      } catch (e) {
        if (stopped) return
        setLogin(null)
        setError(e instanceof Error ? e.message : 'Не удалось проверить вход.')
      }
    }
    timer = window.setTimeout(check, 2000)
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [login, onAuth])

  async function handleClick() {
    setError(null)
    try {
      if (initData) await onAuth({ init_data: initData })
      else setLogin(await api<{ secret: string; url: string }>('/auth/bot-login/start', { method: 'POST' }))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Не удалось начать вход.')
    }
  }

  if (!config) return <div className="h-[52px] animate-pulse rounded-2xl bg-slate-200" aria-hidden="true" />

  return (
    <div>
      {login ? (
        <>
          <a className="btn-primary block w-full py-3.5 text-center text-base" href={login.url} target="_blank" rel="noreferrer">
            Открыть бота
          </a>
          <p className="mt-2 text-center text-xs text-slate-500">
            Нажмите в боте Start и «Да, это я». Эту вкладку не закрывайте.
          </p>
        </>
      ) : (
        <button
          type="button"
          className="btn-primary w-full py-3.5 text-base"
          disabled={busy || !config.telegram_bot_username}
          onClick={handleClick}
        >
          Войти через Telegram
        </button>
      )}
      {!config.telegram_bot_username && (
        <p className="mt-2 text-center text-xs text-slate-500">Вход через Telegram не настроен.</p>
      )}
      <FieldError message={error} />
    </div>
  )
}
