import { useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import { copyToClipboard } from '../lib/clipboard'
import { useMeQuery } from '../lib/queries'
import type { RoleInfo, StaffUser, UsersResponse } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { ConfirmDialog, Dialog, ErrorCard, FieldError, PageShell, Spinner } from '../components/ui'
import { CopyIcon } from '../components/Icons'

export function PeoplePage() {
  const queryClient = useQueryClient()
  const toast = useToast()
  const handleError = useMutationError()
  const [invitePending, setInvitePending] = useState(false)
  const [inviteUrl, setInviteUrl] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [renameTarget, setRenameTarget] = useState<StaffUser | null>(null)
  const [renameText, setRenameText] = useState('')
  const [renameError, setRenameError] = useState<string | null>(null)
  const [renamePending, setRenamePending] = useState(false)
  const [disableTarget, setDisableTarget] = useState<StaffUser | null>(null)
  const [disablePending, setDisablePending] = useState(false)
  const [enablePendingId, setEnablePendingId] = useState<number | null>(null)
  const [rolePending, setRolePending] = useState<string | null>(null)
  const [firstPending, setFirstPending] = useState<string | null>(null)
  const [inviteOpen, setInviteOpen] = useState(false)
  const [inviteType, setInviteType] = useState<'employee' | 'cleaning_responsible' | 'executor'>('employee')
  const [inviteKind, setInviteKind] = useState<string>('employee')
  const meQuery = useMeQuery()

  const usersQuery = useQuery<UsersResponse>({
    queryKey: ['users'],
    queryFn: () => api<UsersResponse>('/users'),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })

  if (usersQuery.isLoading) {
    return (
      <PageShell title="Люди" backFallback="/profile">
        <Spinner />
      </PageShell>
    )
  }
  if (usersQuery.isError || !usersQuery.data) {
    return (
      <PageShell title="Люди" backFallback="/profile">
        <ErrorCard
          text={
            usersQuery.error instanceof ApiError
              ? usersQuery.error.message
              : 'Не удалось загрузить список людей.'
          }
        />
      </PageShell>
    )
  }
  const data = usersQuery.data
  const canManage = data.viewer_can_manage

  async function createInvite() {
    if (invitePending) return
    setInvitePending(true)
    try {
      const result = await api<{ url: string }>('/users/invitations', {
        method: 'POST',
        body: { invite_type: inviteType },
      })
      setInviteUrl(result.url)
      setInviteKind(inviteType)
      setInviteOpen(false)
      setCopied(false)
    } catch (error) {
      handleError(error)
    } finally {
      setInvitePending(false)
    }
  }

  async function copyLink() {
    if (!inviteUrl) return
    const ok = await copyToClipboard(inviteUrl)
    if (ok) {
      setCopied(true)
      toast.push('Ссылка скопирована', 'success')
    } else {
      toast.push('Не удалось скопировать. Выделите ссылку вручную.', 'error')
    }
  }

  function openRename(user: StaffUser) {
    setRenameTarget(user)
    setRenameText(user.full_name)
    setRenameError(null)
  }

  async function submitRename(event: FormEvent) {
    event.preventDefault()
    if (!renameTarget || renamePending) return
    setRenamePending(true)
    setRenameError(null)
    try {
      await api(`/users/${renameTarget.id}/name`, {
        method: 'PATCH',
        body: { full_name: renameText, version: renameTarget.version },
      })
      await queryClient.invalidateQueries()
      setRenameTarget(null)
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else if (error.status === 409) {
          setRenameTarget(null)
          handleError(error)
        } else {
          setRenameError(error.message)
        }
      } else {
        handleError(error)
      }
    } finally {
      setRenamePending(false)
    }
  }

  async function updateEnabled(user: StaffUser, enabled: boolean) {
    try {
      await api(`/users/${user.id}/enabled`, {
        method: 'PATCH',
        body: { enabled, version: user.version },
      })
      await queryClient.invalidateQueries()
      if (enabled) toast.push('Доступ включён', 'success')
      return true
    } catch (error) {
      handleError(error)
      return false
    }
  }

  async function confirmDisable() {
    if (!disableTarget || disablePending) return
    setDisablePending(true)
    const ok = await updateEnabled(disableTarget, false)
    setDisablePending(false)
    if (ok) {
      setDisableTarget(null)
      toast.push('Сотрудник отключён', 'success')
    }
  }

  async function enableUser(user: StaffUser) {
    if (enablePendingId !== null) return
    setEnablePendingId(user.id)
    await updateEnabled(user, true)
    setEnablePendingId(null)
  }

  async function toggleRole(user: StaffUser, role: RoleInfo) {
    if (rolePending) return
    setRolePending(`${user.id}:${role.code}`)
    try {
      await api(`/users/${user.id}/roles/${role.code}`, {
        method: 'PATCH',
        body: { enabled: !user.roles.includes(role.code), version: user.version },
      })
      await queryClient.invalidateQueries()
    } catch (error) {
      handleError(error)
    } finally {
      setRolePending(null)
    }
  }

  async function assignFirst(user: StaffUser, role: RoleInfo) {
    if (firstPending) return
    setFirstPending(`${user.id}:${role.code}`)
    try {
      await api(`/system/roles/${role.code}/first-holder`, {
        method: 'POST',
        body: { user_id: user.id, version: user.version },
      })
      await queryClient.invalidateQueries()
      toast.push(`Роль «${role.label}» назначена`, 'success')
    } catch (error) {
      handleError(error)
    } finally {
      setFirstPending(null)
    }
  }

  return (
    <PageShell
      title="Люди"
      backFallback="/profile"
      subtitle="Список сотрудников офиса. Управлять людьми может обладатель особой роли."
      right={
        canManage ? (
          <button
            type="button"
            className="btn-primary btn-sm"
            disabled={invitePending}
            onClick={() => {
              setInviteType('employee')
              setInviteOpen(true)
            }}
          >
            Пригласить
          </button>
        ) : undefined
      }
    >
      <div className="space-y-3">
        {data.users.map((user) => {
          const toggleRoles = data.roles.filter((role) => role.can_toggle)
          const firstRoles = data.roles.filter((role) => role.can_assign_first && !user.roles.includes(role.code))
          const rolePendingForUser = rolePending?.startsWith(`${user.id}:`) ?? false
          return (
            <article
              key={user.id}
              className={
                'card p-4 ' + (user.is_enabled ? '' : 'bg-slate-50/80 opacity-85')
              }
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="break-words text-[16px] font-bold leading-snug text-slate-900">{user.full_name}</p>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    <span className="chip bg-slate-100 text-slate-600">Сотрудник</span>
                    {user.role_labels.map((label) => (
                      <span key={label} className="chip bg-brand-50 text-brand-800">
                        {label}
                      </span>
                    ))}
                    {user.is_system_admin && (
                      <span className="chip bg-violet-50 text-violet-700">Системный администратор</span>
                    )}
                    {!user.is_enabled && <span className="chip bg-slate-200 text-slate-600">Отключён</span>}
                  </div>
                  {!user.bot_connected && (
                    <p className="mt-2 text-xs font-medium text-amber-700">бот не подключён</p>
                  )}
                  {!user.is_enabled && (
                    <p className="mt-2 text-xs text-slate-500">Не может входить и не получает сообщений. История сохраняется.</p>
                  )}
                </div>
              </div>

              {canManage && (
                <div className="mt-3 flex flex-wrap gap-2">
                  <button type="button" className="btn-secondary btn-sm" onClick={() => openRename(user)}>
                    Изменить имя
                  </button>
                  {user.is_enabled ? (
                    <button type="button" className="btn-ghost btn-sm text-rose-600" onClick={() => setDisableTarget(user)}>
                      Отключить
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="btn-primary btn-sm"
                      disabled={enablePendingId !== null}
                      onClick={() => void enableUser(user)}
                    >
                      {enablePendingId === user.id ? 'Включаем…' : 'Включить'}
                    </button>
                  )}
                </div>
              )}

              {(toggleRoles.length > 0 || firstRoles.length > 0) && (
                <div className="mt-3 space-y-2 border-t border-slate-100 pt-3">
                  {toggleRoles.map((role) => {
                    const active = user.roles.includes(role.code)
                    const busy = rolePending === `${user.id}:${role.code}`
                    return (
                      <label
                        key={role.code}
                        className="flex cursor-pointer items-center justify-between gap-3 rounded-xl bg-slate-50 px-3 py-2.5"
                      >
                        <span className="text-sm font-medium text-slate-700">{role.label}</span>
                        <button
                          type="button"
                          role="switch"
                          aria-checked={active}
                          aria-label={`${role.label}: ${active ? 'вкл' : 'выкл'}`}
                          disabled={rolePendingForUser || (!user.is_enabled && !active)}
                          onClick={() => void toggleRole(user, role)}
                          className={
                            'relative h-7 w-12 shrink-0 rounded-full transition ' +
                            (active ? 'bg-brand-600' : 'bg-slate-300') +
                            (busy ? ' opacity-60' : '')
                          }
                        >
                          <span
                            className={
                              'absolute top-1 h-5 w-5 rounded-full bg-white shadow transition-all ' +
                              (active ? 'left-6' : 'left-1')
                            }
                          />
                        </button>
                      </label>
                    )
                  })}
                  {firstRoles.map((role) => {
                    const busy = firstPending === `${user.id}:${role.code}`
                    return (
                      <button
                        key={role.code}
                        type="button"
                        className="btn-secondary btn-sm w-full justify-start"
                        disabled={!user.is_enabled || firstPending !== null}
                        onClick={() => void assignFirst(user, role)}
                      >
                        {busy ? 'Назначаем…' : `Назначить первым: ${role.label}`}
                      </button>
                    )
                  })}
                </div>
              )}
            </article>
          )
        })}
      </div>

      <div className="mt-4 rounded-2xl border border-slate-200 bg-white/60 px-4 py-3 text-xs leading-relaxed text-slate-500">
        Обладатель особой роли может приглашать, менять чужие имена, отключать и включать людей. Роль
        можно выдавать и снимать только ту, которая есть у вас. Снять роль с единственного обладателя
        или отключить его нельзя.
      </div>

      <Dialog
        open={inviteOpen}
        title="Кого приглашаем?"
        onClose={() => {
          if (!invitePending) setInviteOpen(false)
        }}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" disabled={invitePending} onClick={() => setInviteOpen(false)}>
              Отмена
            </button>
            <button type="button" className="btn-primary flex-1" disabled={invitePending} onClick={() => void createInvite()}>
              {invitePending ? 'Готовим…' : 'Создать ссылку'}
            </button>
          </>
        }
      >
        <p className="text-sm leading-relaxed text-slate-600">
          Выберите тип ссылки. Она одноразовая и действует 7 дней. Роль назначится автоматически после
          перехода по ссылке.
        </p>
        <div className="mt-4 space-y-2">
          <label className="flex cursor-pointer items-start gap-2 rounded-xl border border-slate-200 p-3 text-sm">
            <input
              type="radio"
              name="invite-type"
              checked={inviteType === 'employee'}
              onChange={() => setInviteType('employee')}
            />
            <span>
              <span className="block font-semibold text-slate-800">Сотрудник</span>
              <span className="block text-xs text-slate-500">Обычный сотрудник без особых ролей.</span>
            </span>
          </label>
          <label
            className={
              'flex cursor-pointer items-start gap-2 rounded-xl border border-slate-200 p-3 text-sm ' +
              (meQuery.data?.is_cleaning_responsible ? '' : 'cursor-not-allowed opacity-60')
            }
          >
            <input
              type="radio"
              name="invite-type"
              disabled={!meQuery.data?.is_cleaning_responsible}
              checked={inviteType === 'cleaning_responsible'}
              onChange={() => setInviteType('cleaning_responsible')}
            />
            <span>
              <span className="block font-semibold text-slate-800">Ответственный за уборку</span>
              <span className="block text-xs text-slate-500">
                Ссылку создаёт только ответственный за уборку. Роль назначится автоматически.
              </span>
            </span>
          </label>
          <label
            className={
              'flex cursor-pointer items-start gap-2 rounded-xl border border-slate-200 p-3 text-sm ' +
              (meQuery.data?.is_cleaning_responsible ? '' : 'cursor-not-allowed opacity-60')
            }
          >
            <input
              type="radio"
              name="invite-type"
              disabled={!meQuery.data?.is_cleaning_responsible}
              checked={inviteType === 'executor'}
              onChange={() => setInviteType('executor')}
            />
            <span>
              <span className="block font-semibold text-slate-800">Исполнитель (уборщик)</span>
              <span className="block text-xs text-slate-500">
                Ссылка ведёт в бота: исполнитель нажмёт Start и введёт имя. Доступа в веб-приложение нет.
              </span>
            </span>
          </label>
        </div>
      </Dialog>

      <Dialog
        open={inviteUrl !== null}
        title={
          inviteKind === 'executor'
            ? 'Приглашение исполнителя'
            : inviteKind === 'cleaning_responsible'
              ? 'Приглашение ответственного за уборку'
              : 'Приглашение сотрудника'
        }
        onClose={() => setInviteUrl(null)}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" onClick={() => setInviteUrl(null)}>
              Отмена
            </button>
            <button type="button" className="btn-primary flex-1" onClick={() => void copyLink()}>
              <CopyIcon className="h-4 w-4" />
              {copied ? 'Скопировано' : 'Скопировать'}
            </button>
          </>
        }
      >
        <p className="text-sm leading-relaxed text-slate-600">
          {inviteKind === 'executor'
            ? 'Отправьте ссылку исполнителю. Он откроет её, нажмёт Start в боте и введёт имя. Доступа в веб-приложение у исполнителя нет.'
            : inviteKind === 'cleaning_responsible'
              ? 'Отправьте ссылку ответственному за уборку. Он откроет её, войдёт через Telegram и введёт имя. Роль «Ответственный за уборку» назначится автоматически.'
              : 'Отправьте ссылку новому сотруднику. Она одноразовая и действует 7 дней. Сотрудник откроет её, нажмёт «Войти через Telegram» и введёт имя и фамилию.'}
        </p>
        <div className="mt-3 break-all rounded-2xl bg-slate-100 p-3 font-mono text-xs leading-relaxed text-slate-700">
          {inviteUrl}
        </div>
      </Dialog>

      <Dialog
        open={renameTarget !== null}
        title="Изменить имя"
        onClose={() => {
          if (!renamePending) setRenameTarget(null)
        }}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" disabled={renamePending} onClick={() => setRenameTarget(null)}>
              Отмена
            </button>
            <button type="submit" form="people-rename-form" className="btn-primary flex-1" disabled={renamePending}>
              {renamePending ? 'Сохраняем…' : 'Сохранить'}
            </button>
          </>
        }
      >
        <form id="people-rename-form" onSubmit={submitRename} noValidate>
          <label className="label" htmlFor="people-rename">
            Имя
          </label>
          <input
            id="people-rename"
            className="input"
            value={renameText}
            autoFocus
            onChange={(event) => {
              setRenameText(event.target.value)
              if (renameError) setRenameError(null)
            }}
          />
          <FieldError message={renameError} />
          <p className="mt-1.5 text-xs text-slate-500">От 2 до 60 символов. Имя не должно повторяться.</p>
        </form>
      </Dialog>

      <ConfirmDialog
        open={disableTarget !== null}
        title="Отключить сотрудника?"
        message={
          <>
            <span className="font-semibold text-slate-800">{disableTarget?.full_name}</span> больше не
            сможет входить в систему и получать сообщения. Его отметки и история сохранятся. Включить
            доступ можно будет снова.
          </>
        }
        confirmLabel="Да"
        cancelLabel="Отмена"
        onCancel={() => setDisableTarget(null)}
        onConfirm={() => void confirmDisable()}
        isPending={disablePending}
        danger
      />
    </PageShell>
  )
}
