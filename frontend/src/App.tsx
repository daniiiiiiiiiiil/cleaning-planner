import { useEffect } from 'react'
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom'
import { useMeQuery } from './lib/queries'
import { InvitePage, LoginPage } from './pages/LoginPage'
import { MainPage } from './pages/MainPage'
import { ProfilePage } from './pages/ProfilePage'
import { PeoplePage } from './pages/PeoplePage'
import { TemplatePage } from './pages/TemplatePage'
import { ExecutorsPage } from './pages/ExecutorsPage'
import { SchedulePage } from './pages/SchedulePage'
import { ReminderSettingsPage } from './pages/ReminderSettingsPage'
import { CleaningPage, ExecutorLinkPage, HistoryDetailPage } from './pages/CleaningPages'
import { HistoryPage } from './pages/HistoryPage'
import { ReportPage } from './pages/ReportPage'
import { SystemStatusPage } from './pages/SystemStatusPage'
import { Spinner } from './components/ui'

function InviteRoute() {
  const params = useParams()
  return <InvitePage token={params.token ?? ''} />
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
        <Route path="/" element={<MainPage />} />
        <Route path="/profile" element={<ProfilePage />} />
        <Route path="/people" element={<PeoplePage />} />
        <Route path="/template" element={<TemplatePage />} />
        <Route path="/executors" element={<ExecutorsPage />} />
        <Route path="/schedule" element={<SchedulePage />} />
        <Route path="/schedule/reminder" element={<ReminderSettingsPage />} />
        <Route path="/history" element={<HistoryPage />} />
        <Route path="/history/:date" element={<HistoryDetailPage />} />
        <Route path="/cleaning/:id" element={<CleaningPage />} />
        <Route path="/report" element={<ReportPage />} />
        <Route path="/system" element={<SystemStatusPage />} />
        <Route path="/invite/:token" element={<Navigate to="/" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    )
  }

  return (
    <Routes>
      <Route path="/invite/:token" element={<InviteRoute />} />
      <Route path="/e/:token" element={<ExecutorLinkPage />} />
      <Route path="*" element={<LoginPage />} />
    </Routes>
  )
}
