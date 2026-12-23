import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { Dashboard, Me } from './types'

export const LIVE_INTERVAL = 5000

export function useMeQuery() {
  return useQuery<Me>({
    queryKey: ['me'],
    queryFn: () => api<Me>('/auth/me'),
    retry: false,
    // На экране входа сессии нет: не долбим /auth/me (401) каждые 5 секунд,
    // иначе лишние рендеры могут сбросить ожидание подтверждения bot_login.
    // После входа профиль обновляется каждые 5 секунд.
    refetchInterval: (query) => (query.state.data ? LIVE_INTERVAL : false),
    refetchIntervalInBackground: true,
  })
}

export function useDashboardQuery() {
  return useQuery<Dashboard>({
    queryKey: ['dashboard'],
    queryFn: () => api<Dashboard>('/dashboard'),
    refetchInterval: LIVE_INTERVAL,
    refetchIntervalInBackground: true,
  })
}
