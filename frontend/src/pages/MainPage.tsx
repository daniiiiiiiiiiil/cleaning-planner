import { Link } from 'react-router-dom'
import { weekdayLabel } from '../lib/dates'
import { useDashboardQuery, useMeQuery } from '../lib/queries'
import { ApiError } from '../lib/api'
import type { CleaningSummary } from '../lib/types'
import {
  CalendarIcon,
  ChartIcon,
  ClockIcon,
  HistoryIcon,
  ListIcon,
  UserIcon,
  UsersIcon,
} from '../components/Icons'
import { ErrorCard, Spinner } from '../components/ui'

function HeroStatus({ cleaning }: { cleaning: CleaningSummary }) {
  return <span className="chip shrink-0 bg-white/15 text-white">{cleaning.status_label}</span>
}

export function MainPage() {
  const meQuery = useMeQuery()
  const dashboard = useDashboardQuery()
  const me = meQuery.data
  const nearest = dashboard.data?.nearest ?? null
  const responsible = me?.is_cleaning_responsible === true

  return (
    <div className="container-app safe-bottom pt-6">
      <header className="flex items-start justify-between gap-3">
        <div>
          <p className="eyebrow">Офис-бот</p>
          <h1 className="mt-1 text-[32px] font-extrabold leading-tight tracking-tight text-slate-900">
            Уборка офиса
          </h1>
          {dashboard.data && (
            <p className="mt-1 text-sm text-slate-500">Сегодня, {dashboard.data.today_label}</p>
          )}
        </div>
        <Link to="/profile" className="btn-secondary btn-sm mt-1 shrink-0">
          <UserIcon className="h-4 w-4" />
          Профиль
        </Link>
      </header>

      <div className="mt-6">
        {dashboard.isLoading && (
          <div className="card">
            <Spinner />
          </div>
        )}
        {dashboard.isError && (
          <ErrorCard
            text={
              dashboard.error instanceof ApiError
                ? dashboard.error.message
                : 'Не удалось загрузить данные. Попробуйте позже.'
            }
          />
        )}
        {dashboard.data && nearest && (
          <section className="card overflow-hidden">
            <div className="bg-gradient-to-br from-brand-700 via-brand-800 to-brand-900 p-5 text-white">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-sm font-medium text-brand-100">Ближайшая уборка</p>
                  <p className="mt-1.5 text-[42px] font-extrabold leading-none tracking-tight">
                    {nearest.date_label}
                  </p>
                  <p className="mt-2 text-sm text-brand-100">{weekdayLabel(nearest.date)}</p>
                </div>
                <HeroStatus cleaning={nearest} />
              </div>
              <div className="mt-4 min-h-[22px] text-sm text-brand-100">
                {nearest.executor ? (
                  <span>Исполнитель: {nearest.executor.name}</span>
                ) : (
                  <span>Исполнитель не назначен</span>
                )}
              </div>
              {nearest.is_today && (
                <Link
                  to={`/cleaning/${nearest.id}`}
                  className="btn mt-4 w-full bg-white py-3.5 text-base text-brand-800 hover:bg-brand-50"
                >
                  Открыть чек-лист
                </Link>
              )}
            </div>
            {nearest.is_today && nearest.items_total > 0 && (
              <div className="flex items-center justify-between gap-3 px-5 py-3 text-sm text-slate-500">
                <span>Выполнено сегодня</span>
                <span className="font-semibold text-slate-700">
                  {nearest.items_done} из {nearest.items_total}
                </span>
              </div>
            )}
          </section>
        )}
        {dashboard.data && !nearest && (
          <section className="card p-6">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-brand-50 text-brand-700">
              <CalendarIcon className="h-6 w-6" />
            </div>
            <h2 className="mt-4 text-xl font-bold text-slate-900">Ближайших уборок нет</h2>
            <p className="mt-1.5 text-sm leading-relaxed text-slate-500">
              {responsible
                ? 'Добавьте дату в расписании или настройте повтор — уборка появится здесь.'
                : 'Когда ответственный назначит уборку, её дата появится здесь.'}
            </p>
            {responsible && (
              <Link to="/schedule" className="btn-primary mt-4 w-full">
                Перейти в расписание
              </Link>
            )}
          </section>
        )}
      </div>

      <div className="mt-6 space-y-3">
        <h2 className="section-title">Разделы</h2>
        <div className="grid grid-cols-2 gap-3">
          {responsible && (
            <>
              <ActionTile to="/template" title="Шаблон" icon={<ListIcon className="h-5 w-5" />} />
              <ActionTile to="/schedule" title="Расписание" icon={<CalendarIcon className="h-5 w-5" />} />
              <ActionTile to="/executors" title="Исполнители" icon={<UsersIcon className="h-5 w-5" />} />
            </>
          )}
          <ActionTile to="/history" title="История" icon={<HistoryIcon className="h-5 w-5" />} />
        </div>
      </div>

      {responsible && (
        <div className="mt-5 flex items-center gap-2 rounded-2xl border border-brand-100 bg-brand-50/70 px-4 py-3 text-xs leading-relaxed text-brand-900">
          <ClockIcon className="h-4 w-4 shrink-0" />
          <span>
            Напоминания сотрудникам и задания исполнителям настраиваются в расписании — кнопка
            «Напоминание».
          </span>
        </div>
      )}
    </div>
  )
}

function ActionTile({ to, title, icon }: { to: string; title: string; icon: React.ReactNode }) {
  return (
    <Link
      to={to}
      className="card flex min-h-[92px] flex-col justify-between gap-4 p-4 transition hover:-translate-y-0.5 hover:border-brand-200"
    >
      <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-50 text-brand-700">
        {icon}
      </span>
      <span className="text-[15px] font-bold text-slate-900">{title}</span>
    </Link>
  )
}
