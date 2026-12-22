import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { Dashboard, Me } from './types'

export const LIVE_INTERVAL = 5000

export function useMeQuery() {
  return useQuery<Me>({
    queryKey: ['me'],
    queryFn: () => api<Me>('/auth/me'),
    retry: false,
    refetchInterval: 10000,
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
