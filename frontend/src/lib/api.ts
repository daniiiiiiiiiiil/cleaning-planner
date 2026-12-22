export class ApiError extends Error {
  status: number
  network: boolean

  constructor(message: string, status: number, network = false) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.network = network
  }
}

interface ApiOptions {
  method?: string
  body?: unknown
  headers?: Record<string, string>
  keepalive?: boolean
}

export async function api<T>(path: string, options: ApiOptions = {}): Promise<T> {
  const url = path.startsWith('/api') ? path : `/api${path}`
  let response: Response
  try {
    response = await fetch(url, {
      method: options.method ?? 'GET',
      credentials: 'include',
      headers: {
        ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(options.headers ?? {}),
      },
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      keepalive: options.keepalive,
    })
  } catch {
    throw new ApiError('Нет связи, изменение не сохранено', 0, true)
  }
  let data: unknown = null
  const text = await response.text()
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }
  if (!response.ok) {
    const detail =
      typeof data === 'object' && data !== null && 'detail' in data
        ? String((data as { detail: unknown }).detail)
        : 'Не удалось выполнить действие. Попробуйте ещё раз.'
    throw new ApiError(detail, response.status)
  }
  return data as T
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return 'Неизвестная ошибка'
}
