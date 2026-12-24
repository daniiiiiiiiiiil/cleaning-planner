import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { ArrowLeftIcon } from './Icons'

export function Spinner({ label = 'Загрузка…' }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-3 py-10 text-sm text-slate-500" role="status">
      <svg className="h-5 w-5 animate-spin text-brand-700" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.2" strokeWidth="3" />
        <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
      </svg>
      {label}
    </div>
  )
}

export function BackButton({ fallback = '/' }: { fallback?: string }) {
  const navigate = useNavigate()
  const location = useLocation()
  return (
    <button
      type="button"
      className="btn-ghost -ml-2.5 min-h-[40px] px-2.5 text-sm"
      onClick={() => {
        if (location.key === 'default') navigate(fallback)
        else navigate(-1)
      }}
    >
      <ArrowLeftIcon className="h-4 w-4" />
      Назад
    </button>
  )
}

interface PageShellProps {
  title: string
  subtitle?: string
  backFallback?: string
  right?: ReactNode
  children: ReactNode
  embedded?: boolean
}

export function PageShell({ title, subtitle, right, backFallback = '/', children, embedded = false }: PageShellProps) {
  if (embedded) return <div className="space-y-4">{children}</div>
  return (
    <div className="container-app pt-6 sm:pt-8">
      <BackButton fallback={backFallback} />
      <div className="mb-5 flex items-start justify-between gap-3">
        <div>
          <h1 className="text-[28px] font-semibold leading-[1.15] tracking-[-0.04em] text-ink sm:text-[36px]">{title}</h1>
          {subtitle && <p className="mt-1.5 text-sm leading-relaxed text-slate-500">{subtitle}</p>}
        </div>
        {right && <div className="mt-1 shrink-0">{right}</div>}
      </div>
      {children}
    </div>
  )
}

interface DialogProps {
  open: boolean
  title: string
  onClose: () => void
  children: ReactNode
  footer?: ReactNode
  size?: 'md' | 'lg'
}

export function Dialog({ open, title, onClose, children, footer, size = 'md' }: DialogProps) {
  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])
  if (!open) return null
  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-slate-900/40 backdrop-blur-[2px] sm:items-center sm:p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={
          'max-h-[92vh] w-full overflow-y-auto rounded-t-2xl border border-[#e5e7eb] bg-white p-5 shadow-2xl sm:rounded-2xl ' +
          (size === 'lg' ? 'sm:max-w-3xl' : 'sm:max-w-md')
        }
      >
        <h2 className="text-[22px] font-semibold tracking-[-0.02em] text-ink">{title}</h2>
        <div className="mt-3">{children}</div>
        {footer && <div className="mt-5 flex gap-2">{footer}</div>}
      </div>
    </div>
  )
}

interface ConfirmDialogProps {
  open: boolean
  title: string
  message: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  onConfirm: () => void
  onCancel: () => void
  isPending?: boolean
  danger?: boolean
}

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = 'Да',
  cancelLabel = 'Отмена',
  onConfirm,
  onCancel,
  isPending = false,
  danger = false,
}: ConfirmDialogProps) {
  return (
    <Dialog
      open={open}
      title={title}
      onClose={() => {
        if (!isPending) onCancel()
      }}
      footer={
        <>
          <button type="button" className="btn-secondary flex-1" onClick={onCancel} disabled={isPending}>
            {cancelLabel}
          </button>
          <button
            type="button"
            className={(danger ? 'btn-danger' : 'btn-primary') + ' flex-1'}
            onClick={onConfirm}
            disabled={isPending}
          >
            {isPending ? 'Подождите…' : confirmLabel}
          </button>
        </>
      }
    >
      <div className="text-[15px] leading-relaxed text-slate-600">{message}</div>
    </Dialog>
  )
}

export function FieldError({ message }: { message?: string | null }) {
  if (!message) return null
  return (
    <p className="field-error" role="alert">
      {message}
    </p>
  )
}

export function ErrorCard({ text }: { text: string }) {
  return (
    <div className="card border-rose-200 bg-rose-50/60 p-4 text-sm font-medium text-rose-700" role="alert">
      {text}
    </div>
  )
}

export const STATUS_CHIP: Record<string, string> = {
  planned: 'bg-sky-100 text-sky-800',
  in_progress: 'bg-sky-100 text-sky-800',
  completed: 'bg-emerald-100 text-emerald-800',
  not_done: 'bg-rose-100 text-rose-700',
  cancelled: 'bg-slate-200 text-slate-600',
}

export function StatusChip({ status, label }: { status: string; label: string }) {
  return <span className={'chip ' + (STATUS_CHIP[status] ?? 'bg-slate-100 text-slate-700')}>{label}</span>
}
