import { Link } from 'react-router-dom'
import { weekdayLabel } from '../lib/dates'
import { useDashboardQuery, useMeQuery } from '../lib/queries'
import { ApiError } from '../lib/api'
import type { CleaningSummary } from '../lib/types'
import {
  CalendarIcon,
  ClockIcon,
  HistoryIcon,
  ListIcon,
  UserIcon,
  UsersIcon,
} from '../components/Icons'
import { ErrorCard, Spinner, StatusChip } from '../components/ui'

function CleaningCard({ cleaning, showDate = false }: { cleaning: CleaningSummary; showDate?: boolean }) {
  return (
    <article className="card p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          {showDate && (
            <p className="text-lg font-bold leading-none text-slate-900">{cleaning.date_label}</p>
          )}
          {showDate && <p className="mt-1 text-xs text-slate-500">{weekdayLabel(cleaning.date)}</p>}
          <p className={(showDate ? 'mt-2 ' : '') + 'text-sm font-semibold text-slate-800'}>
            {cleaning.template_name ?? 'Уборка офиса'}
          </p>
        </div>
        <StatusChip status={cleaning.status} label={cleaning.status_label} />
      </div>
      <div className="mt-3 space-y-1 text-sm text-slate-600">
        <p>
          {cleaning.start_time} · {cleaning.place}
        </p>
        <p className="flex items-center gap-1.5">
          <UserIcon className="h-4 w-4 text-slate-400" />
          {cleaning.executor ? cleaning.executor.name : 'Исполнитель не назначен'}
        </p>
        {cleaning.items_total > 0 && (
          <p className="text-xs text-slate-500">
            Выполнено {cleaning.items_done} из {cleaning.items_total}
          </p>
        )}
      </div>
      <Link to={`/cleaning/${cleaning.id}`} className="btn-primary btn-sm mt-3 w-full">
        Открыть чек-лист
      </Link>
    </article>
  )
}

export function MainPage() {
  const meQuery = useMeQuery()
  const dashboard = useDashboardQuery()
  const me = meQuery.data
  const responsible = me?.is_cleaning_responsible === true
  const todayCleanings = dashboard.data?.today_cleanings ?? []
  const upcoming = dashboard.data?.upcoming ?? []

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

        {dashboard.data && todayCleanings.length > 0 && (
          <section>
            <h2 className="section-title mb-3">Сегодня</h2>
            <div className="space-y-3">
              {todayCleanings.map((cleaning) => (
                <CleaningCard key={cleaning.id} cleaning={cleaning} />
              ))}
            </div>
          </section>
        )}

        {dashboard.data && upcoming.length > 0 && (
          <section className={todayCleanings.length > 0 ? 'mt-6' : ''}>
            <h2 className="section-title mb-3">Ближайшие уборки</h2>
            <div className="space-y-3">
              {upcoming.map((cleaning) => (
                <CleaningCard key={cleaning.id} cleaning={cleaning} showDate />
              ))}
            </div>
          </section>
        )}

        {dashboard.data && todayCleanings.length === 0 && upcoming.length === 0 && (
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
              <ActionTile to="/template" title="Шаблоны" icon={<ListIcon className="h-5 w-5" />} />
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
            Напоминания сотрудникам и задания исполнителям настраиваются по каждому шаблону — кнопка
            «Напоминание» в расписании.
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
