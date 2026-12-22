import { createContext, useCallback, useContext, useRef, useState } from 'react'
import type { ReactNode } from 'react'

type ToastKind = 'success' | 'error' | 'info'

interface ToastItem {
  id: number
  text: string
  kind: ToastKind
}

interface ToastContextValue {
  push: (text: string, kind?: ToastKind) => void
}

const ToastContext = createContext<ToastContextValue>({ push: () => undefined })

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])
  const nextId = useRef(0)

  const push = useCallback((text: string, kind: ToastKind = 'info') => {
    const id = ++nextId.current
    setItems((current) => [...current.slice(-3), { id, text, kind }])
    window.setTimeout(() => {
      setItems((current) => current.filter((item) => item.id !== id))
    }, 5000)
  }, [])

  return (
    <ToastContext.Provider value={{ push }}>
      {children}
      <div
        className="pointer-events-none fixed inset-x-0 bottom-4 z-[100] flex flex-col items-center gap-2 px-4"
        aria-live="polite"
      >
        {items.map((item) => (
          <div
            key={item.id}
            role={item.kind === 'error' ? 'alert' : 'status'}
            className={
              'pointer-events-auto w-full max-w-md rounded-2xl px-4 py-3 text-sm font-medium shadow-lg ring-1 ' +
              (item.kind === 'error'
                ? 'bg-rose-600 text-white ring-rose-700'
                : item.kind === 'success'
                  ? 'bg-brand-700 text-white ring-brand-800'
                  : 'bg-slate-900 text-white ring-slate-800')
            }
          >
            {item.text}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast() {
  return useContext(ToastContext)
}
