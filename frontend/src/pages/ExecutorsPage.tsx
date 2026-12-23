import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import { copyToClipboard } from '../lib/clipboard'
import type { Executor, ExecutorInviteResponse, ExecutorsResponse } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { ConfirmDialog, Dialog, ErrorCard, PageShell, Spinner } from '../components/ui'
import { CopyIcon, PlusIcon } from '../components/Icons'

export function ExecutorsPage() {
  const queryClient = useQueryClient()
  const toast = useToast()
  const handleError = useMutationError()
  const [invite, setInvite] = useState<ExecutorInviteResponse | null>(null)
  const [invitePending, setInvitePending] = useState(false)
  const [copied, setCopied] = useState(false)
  const [revokeTarget, setRevokeTarget] = useState<Executor | null>(null)
  const [revokePending, setRevokePending] = useState(false)
  const [reissuePendingId, setReissuePendingId] = useState<number | null>(null)
  const [reissueTarget, setReissueTarget] = useState<Executor | null>(null)

  const executorsQuery = useQuery<ExecutorsResponse>({
    queryKey: ['executors'],
    queryFn: () => api<ExecutorsResponse>('/executors'),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })

  if (executorsQuery.isLoading) {
    return (
      <PageShell title="Исполнители" backFallback="/">
        <Spinner />
      </PageShell>
    )
  }
  if (executorsQuery.isError || !executorsQuery.data) {
    return (
      <PageShell title="Исполнители" backFallback="/">
        <ErrorCard
          text={
            executorsQuery.error instanceof ApiError
              ? executorsQuery.error.message
              : 'Не удалось загрузить исполнителей.'
          }
        />
      </PageShell>
    )
  }
  const executors = executorsQuery.data.items

  async function createInvite() {
    if (invitePending) return
    setInvitePending(true)
    try {
      const result = await api<ExecutorInviteResponse>('/executors/invitations', { method: 'POST' })
      setInvite(result)
      setCopied(false)
    } catch (error) {
      handleError(error)
    } finally {
      setInvitePending(false)
    }
  }

  async function copyInvite() {
    if (!invite) return
    const ok = await copyToClipboard(invite.url)
    if (ok) {
      setCopied(true)
      toast.push('Ссылка скопирована', 'success')
    } else {
      toast.push('Не удалось скопировать. Выделите ссылку вручную.', 'error')
    }
  }

  async function confirmRevoke() {
    if (!revokeTarget || revokePending) return
    setRevokePending(true)
    try {
      await api(`/executors/${revokeTarget.id}/revoke`, {
        method: 'POST',
        body: { version: revokeTarget.version },
      })
      await queryClient.invalidateQueries()
      toast.push('Ссылка отозвана', 'success')
      setRevokeTarget(null)
    } catch (error) {
      handleError(error)
      setRevokeTarget(null)
    } finally {
      setRevokePending(false)
    }
  }

  async function reissue(executor: Executor) {
    if (reissuePendingId !== null) return
    setReissuePendingId(executor.id)
    try {
      const result = await api<Executor>(`/executors/${executor.id}/reissue`, {
        method: 'POST',
        body: { version: executor.version },
      })
      await queryClient.invalidateQueries()
      const sent = result.links_sent ?? 0
      toast.push(
        sent > 0 ? `Доступ возвращён. Отправлено новых ссылок: ${sent}` : 'Доступ возвращён',
        'success',
      )
      setReissueTarget(null)
    } catch (error) {
      handleError(error)
    } finally {
      setReissuePendingId(null)
    }
  }

  return (
    <PageShell
      title="Исполнители"
      backFallback="/"
      subtitle="Исполнитель открывает одноразовую ссылку в Telegram-боте и вводит имя. Удалить исполнителя нельзя — доступ можно отозвать."
      right={
        <button type="button" className="btn-primary btn-sm" disabled={invitePending} onClick={() => void createInvite()}>
          <PlusIcon className="h-4 w-4" />
          {invitePending ? 'Готовим…' : 'Добавить исполнителя'}
        </button>
      }
    >
      {executors.length === 0 ? (
        <section className="card p-6 text-center">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-brand-50 text-brand-700">
            <PlusIcon className="h-6 w-6" />
          </div>
          <h2 className="mt-4 text-xl font-bold text-slate-900">Исполнителей пока нет</h2>
          <p className="mx-auto mt-1.5 max-w-sm text-sm leading-relaxed text-slate-500">
            Нажмите «Добавить исполнителя» и отправьте полученную ссылку человеку, который будет убирать
            офис. После входа в боте он появится в списке.
          </p>
          <button type="button" className="btn-primary mt-5 w-full" disabled={invitePending} onClick={() => void createInvite()}>
            Добавить исполнителя
          </button>
        </section>
      ) : (
        <div className="space-y-3">
          {executors.map((executor) => {
            const reissueBusy = reissuePendingId === executor.id
            return (
              <article key={executor.id} className="card p-4">
                <div className="flex items-start gap-3">
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[#f5f5f5] text-sm font-semibold text-ink">
                    {executor.name.slice(0, 1).toUpperCase()}
                  </span>
                  <div className="min-w-0">
                    <p className="break-words text-[17px] font-bold text-slate-900">{executor.name}</p>
                    {executor.is_revoked ? (
                      <span className="chip mt-2 bg-rose-100 text-rose-700">Ссылка отозвана</span>
                    ) : (
                      <span className="chip mt-2 bg-emerald-100 text-emerald-800">Активен</span>
                    )}
                  </div>
                </div>
                <div className="mt-3 flex flex-wrap gap-2">
                  <button
                    type="button"
                    className="btn-secondary btn-sm"
                    disabled={reissuePendingId !== null}
                    onClick={() => setReissueTarget(executor)}
                  >
                    {reissueBusy ? 'Готовим ссылки…' : 'Выдать новую ссылку'}
                  </button>
                  {!executor.is_revoked && (
                    <button
                      type="button"
                      className="btn-ghost btn-sm text-rose-600"
                      onClick={() => setRevokeTarget(executor)}
                    >
                      Отозвать
                    </button>
                  )}
                </div>
              </article>
            )
          })}
          <div className="rounded-2xl border border-slate-200 bg-white/60 px-4 py-3 text-xs leading-relaxed text-slate-500">
            «Отозвать» отключает все ссылки исполнителя и убирает его из выбора. Прежние отметки сохраняют
            имя. «Выдать новую ссылку» возвращает доступ и отправляет новые ссылки на назначенные уборки.
          </div>
        </div>
      )}

      <Dialog
        open={invite !== null}
        title="Приглашение исполнителя"
        onClose={() => setInvite(null)}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" onClick={() => setInvite(null)}>
              Отмена
            </button>
            <button type="button" className="btn-primary flex-1" onClick={() => void copyInvite()}>
              <CopyIcon className="h-4 w-4" />
              {copied ? 'Скопировано' : 'Скопировать'}
            </button>
          </>
        }
      >
        <p className="text-sm leading-relaxed text-slate-600">
          Отправьте эту ссылку исполнителю в Telegram. Он откроет бота «Офис-бот», нажмёт Start и введёт
          имя. Ссылка одноразовая и действует 7 дней.
        </p>
        <div className="mt-3 break-all rounded-2xl bg-slate-100 p-3 font-mono text-xs leading-relaxed text-slate-700">
          {invite?.url}
        </div>
      </Dialog>

      <ConfirmDialog
        open={revokeTarget !== null}
        title="Отозвать исполнителя?"
        message={
          <>
            <span className="font-semibold text-slate-800">{revokeTarget?.name}</span> больше не сможет
            открывать чек-лист: все его ссылки перестанут действовать, и он исчезнет из выбора. Прежние
            отметки сохранят имя.
          </>
        }
        confirmLabel="Да"
        cancelLabel="Отмена"
        danger
        isPending={revokePending}
        onCancel={() => setRevokeTarget(null)}
        onConfirm={() => void confirmRevoke()}
      />

      <ConfirmDialog
        open={reissueTarget !== null}
        title="Выдать новую ссылку?"
        message={
          <>
            Доступ исполнителя <span className="font-semibold text-slate-800">{reissueTarget?.name}</span>{' '}
            будет возвращён. Ему отправятся новые ссылки на назначенные уборки. Старые ссылки останутся
            недействительными.
          </>
        }
        confirmLabel="Да"
        cancelLabel="Отмена"
        isPending={reissuePendingId !== null}
        onCancel={() => setReissueTarget(null)}
        onConfirm={() => {
          if (reissueTarget) void reissue(reissueTarget)
        }}
      />
    </PageShell>
  )
}
