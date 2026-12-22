import { useCallback } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from './api'
import { useToast } from '../components/Toast'

/** Показывает понятную ошибку и при конфликте обновляет показанное состояние. */
export function useMutationError() {
  const toast = useToast()
  const queryClient = useQueryClient()
  return useCallback(
    (error: unknown, fallback = 'Не удалось выполнить действие.') => {
      if (error instanceof ApiError) {
        if (error.network || error.status === 0) {
          toast.push('Нет связи, изменение не сохранено', 'error')
          return
        }
        toast.push(error.message || fallback, 'error')
        if (error.status === 409) {
          void queryClient.invalidateQueries()
        }
        return
      }
      toast.push('Нет связи, изменение не сохранено', 'error')
    },
    [queryClient, toast],
  )
}
