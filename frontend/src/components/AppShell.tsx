import { useState } from 'react'
import { Link, NavLink, Outlet, useNavigate, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '../lib/api'
import { useMeQuery } from '../lib/queries'
import { useToast } from './Toast'
import { Dialog, Spinner } from './ui'
import {
  CalendarIcon,
  ChartIcon,
  CheckIcon,
  ListIcon,
  UsersIcon,
} from './Icons'
import { SchedulePage } from '../pages/SchedulePage'
import { ReminderSettingsPanel } from '../pages/ReminderSettingsPage'

interface TabDefinition {
  to: string
  label: string
  icon: React.ReactNode
  visible: boolean
  end?: boolean
}

export function AppShell() {
  const meQuery = useMeQuery()
  const me = meQuery.data
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const toast = useToast()
  const [searchParams, setSearchParams] = useSearchParams()
  const [loggingOut, setLoggingOut] = useState(false)

  if (!me) return <Spinner />

  const canClean = me.is_cleaning_responsible === true
  const canPeople = me.has_any_special === true || me.is_system_admin === true
  const tabs: TabDefinition[] = [
    { to: '/calendar', label: 'Календарь', icon: <CalendarIcon className="h-4 w-4" />, visible: true },
    { to: '/checklist', label: 'Чек-лист', icon: <CheckIcon className="h-4 w-4" />, visible: true },
    { to: '/report', label: 'Отчёт', icon: <ChartIcon className="h-4 w-4" />, visible: canClean },
    { to: '/template', label: 'Шаблон', icon: <ListIcon className="h-4 w-4" />, visible: canClean },
    { to: '/executors', label: 'Исполнители', icon: <UsersIcon className="h-4 w-4" />, visible: canClean },
    { to: '/people', label: 'Люди', icon: <UsersIcon className="h-4 w-4" />, visible: canPeople },
  ]
  const visibleTabs = tabs.filter((tab) => tab.visible)
  const panel = searchParams.get('panel')
  const initial = me.full_name.trim().slice(0, 1).toUpperCase() || 'О'

  async function logout() {
    if (loggingOut) return
    setLoggingOut(true)
    try {
      await api('/auth/logout', { method: 'POST' })
      queryClient.clear()
      navigate('/')
    } catch (error) {
      toast.push(errorMessage(error), 'error')
    } finally {
      setLoggingOut(false)
    }
  }

  function closePanel() {
    const next = new URLSearchParams(searchParams)
    next.delete('panel')
    setSearchParams(next, { replace: true })
  }

  return (
    <div className="min-h-screen bg-paper">
      <header className="sticky top-0 z-30 border-b border-[#e5e7eb] bg-white/95 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-[1200px] items-center justify-between gap-3 px-4 sm:px-6">
          <Link to="/calendar" className="flex shrink-0 items-center gap-2.5 text-ink" aria-label="Офис-бот — календарь">
            <span className="flex h-9 w-9 items-center justify-center rounded-full bg-ink text-sm font-semibold text-white">
              О
            </span>
            <span className="hidden text-lg font-semibold tracking-[-0.04em] sm:inline">Офис-бот</span>
          </Link>

          <div className="flex min-w-0 items-center gap-1.5 sm:gap-3">
            <Link
              to="/profile"
              aria-label="Профиль"
              className="flex min-w-0 items-center gap-2 rounded-full px-1.5 py-1.5 text-sm font-medium text-[#374151] transition hover:bg-slate-50"
            >
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#f5f5f5] text-xs font-semibold text-ink">
                {initial}
              </span>
              <span className="hidden max-w-[160px] truncate md:inline">{me.full_name}</span>
              <span>Профиль</span>
            </Link>
            <button
              type="button"
              className="min-h-[40px] rounded-lg px-2.5 text-sm font-medium text-[#374151] transition hover:bg-slate-50 disabled:opacity-50"
              disabled={loggingOut}
              onClick={() => void logout()}
            >
              {loggingOut ? 'Выходим…' : 'Выйти'}
            </button>
          </div>
        </div>

        <nav
          aria-label="Основные разделы"
          className="no-scrollbar overflow-x-auto border-t border-[#f3f4f6]"
        >
          <div className="mx-auto max-w-[1200px] px-4 py-3 sm:px-6">
            <div className="inline-flex w-max items-center gap-0.5 rounded-full bg-[#f5f5f5] p-1.5">
              {visibleTabs.map((tab) => (
                <NavLink
                  key={tab.to}
                  to={tab.to}
                  end={tab.to === '/calendar'}
                  className={({ isActive }) =>
                    'inline-flex min-h-[40px] shrink-0 items-center gap-1.5 rounded-full px-3.5 text-sm font-medium transition sm:px-4 ' +
                    (isActive
                      ? 'bg-white text-ink shadow-[0_1px_2px_rgba(0,0,0,0.08)]'
                      : 'text-[#6b7280] hover:text-ink')
                  }
                >
                  {tab.icon}
                  {tab.label}
                </NavLink>
              ))}
            </div>
          </div>
        </nav>
      </header>

      <main className="min-w-0">
        <Outlet />
      </main>

      <Dialog open={panel === 'repeats'} title="Повторы и расписание" size="lg" onClose={closePanel}>
        <SchedulePage embedded />
      </Dialog>
      <Dialog open={panel === 'reminders'} title="Настройки напоминания" size="lg" onClose={closePanel}>
        <ReminderSettingsPanel embedded />
      </Dialog>
    </div>
  )
}
