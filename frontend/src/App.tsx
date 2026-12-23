import { useEffect } from 'react'
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom'
import { useMeQuery } from './lib/queries'
import { LoginPage } from './pages/LoginPage'
import { AppShell } from './components/AppShell'
import { CalendarPage } from './pages/CalendarPage'
import { ProfilePage } from './pages/ProfilePage'
import { PeoplePage } from './pages/PeoplePage'
import { TemplatePage } from './pages/TemplatePage'
import { ExecutorsPage } from './pages/ExecutorsPage'
import { InvitationsPage } from './pages/InvitationsPage'
import { ChecklistPage, ExecutorLinkPage } from './pages/CleaningPages'
import { ReportPage } from './pages/ReportPage'
import { SystemStatusPage } from './pages/SystemStatusPage'
import { SchedulePage } from './pages/SchedulePage'
import { ReminderSettingsPage } from './pages/ReminderSettingsPage'
import { Spinner } from './components/ui'

function HistoryRedirect() {
  const params = useParams()
  return <Navigate to={`/calendar?date=${params.date ?? ''}`} replace />
}

function CleaningRedirect() {
  const params = useParams()
  return <Navigate to={`/checklist/${params.id ?? ''}`} replace />
}

function FullScreenLoader() {
  return (
      <div className="flex min-h-screen items-center justify-center bg-paper">
        <div className="flex flex-col items-center gap-4">
          <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-brand-700 text-2xl font-black text-white shadow-card">
            О
          </div>
          <Spinner label="Офис-бот…" />
        </div>
      </div>
  )
}

export default function App() {
  const meQuery = useMeQuery()
  const location = useLocation()

  useEffect(() => {
    const webApp = window.Telegram?.WebApp
    try {
      webApp?.ready?.()
      webApp?.expand?.()
    } catch {
      // вне Telegram скрипт может отсутствовать — это нормально
    }
  }, [])

  // Персональная ссылка исполнителя работает без входа и без загрузки профиля.
  if (location.pathname.startsWith('/e/')) {
    return (
        <Routes>
          <Route path="/e/:token" element={<ExecutorLinkPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
    )
  }

  if (meQuery.isLoading) return <FullScreenLoader />

  if (meQuery.data) {
    return (
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/" element={<Navigate to="/calendar" replace />} />
            <Route path="/calendar" element={<CalendarPage />} />
            <Route path="/checklist" element={<ChecklistPage />} />
            <Route path="/checklist/:id" element={<ChecklistPage />} />
            <Route path="/profile" element={<ProfilePage />} />
            <Route path="/people" element={<PeoplePage />} />
            <Route path="/template" element={<TemplatePage />} />
            <Route path="/executors" element={<ExecutorsPage />} />
            <Route path="/invitations" element={<InvitationsPage />} />
            <Route path="/report" element={<ReportPage />} />
            <Route path="/system" element={<SystemStatusPage />} />
            <Route path="/history" element={<Navigate to="/calendar" replace />} />
            <Route path="/history/:date" element={<HistoryRedirect />} />
            <Route path="/cleaning/:id" element={<CleaningRedirect />} />
            <Route path="/schedule" element={<SchedulePage />} />
            <Route path="/schedule/reminder" element={<ReminderSettingsPage />} />
            <Route path="/invite/:token" element={<Navigate to="/" replace />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
    )
  }

  return (
      <Routes>
        <Route path="/e/:token" element={<ExecutorLinkPage />} />
        <Route path="*" element={<LoginPage />} />
      </Routes>
  )
}
