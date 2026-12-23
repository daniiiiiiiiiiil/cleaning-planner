import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import type { QueryKey } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import { weekdayLabel } from '../lib/dates'
import type { CleaningDetail, CleaningItem } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from './Toast'
import { CheckIcon } from './Icons'
import { ConfirmDialog, Dialog, FieldError, StatusChip } from './ui'

interface CleaningViewProps {
  detail: CleaningDetail
  mode: 'staff' | 'link'
  token?: string
  queryKey: QueryKey
}

export function CleaningView({ detail, mode, token, queryKey }: CleaningViewProps) {
  const queryClient = useQueryClient()
  const toast = useToast()
  const handleError = useMutationError()
  const [pendingItemId, setPendingItemId] = useState<number | null>(null)
  const [completing, setCompleting] = useState(false)
  const [confirmComplete, setConfirmComplete] = useState(false)
  const [correcting, setCorrecting] = useState(false)
  const [commentItem, setCommentItem] = useState<CleaningItem | null>(null)
  const [commentText, setCommentText] = useState('')
  const [commentError, setCommentError] = useState<string | null>(null)
  const [commentSaving, setCommentSaving] = useState(false)

  const editable = detail.can_edit || (detail.can_correct && correcting)
  const busy = pendingItemId !== null || completing
  const missingCount = detail.items.filter((item) => !item.is_checked).length
  const percent = detail.counts.total > 0 ? Math.round((detail.counts.done / detail.counts.total) * 100) : 0
  const linkBase = `/public/executor-link/${encodeURIComponent(token ?? '')}`

  const applyDetail = (data: CleaningDetail) => {
    queryClient.setQueryData(queryKey, data)
    void queryClient.invalidateQueries({
      predicate: (query) => query.queryKey[0] !== queryKey[0],
    })
  }

  const itemUrl = (item: CleaningItem) =>
    mode === 'link'
      ? `${linkBase}/items/${item.id}`
      : `/cleanings/${detail.id}/items/${item.id}`

  const completeUrl =
    mode === 'link' ? `${linkBase}/complete` : `/cleanings/${detail.id}/complete`

  async function toggleItem(item: CleaningItem) {
    if (!editable || busy) return
    setPendingItemId(item.id)
    try {
      const data = await api<CleaningDetail>(itemUrl(item), {
        method: 'PATCH',
        body: { checked: !item.is_checked, version: item.version },
      })
      applyDetail(data)
    } catch (error) {
      handleError(error)
      if (error instanceof ApiError && error.status === 409) {
        void queryClient.invalidateQueries({ queryKey })
      }
    } finally {
      setPendingItemId(null)
    }
  }

  function openComment(item: CleaningItem) {
    setCommentItem(item)
    setCommentText(item.comment ?? '')
    setCommentError(null)
  }

  async function saveComment() {
    if (!commentItem || commentSaving) return
    setCommentSaving(true)
    setCommentError(null)
    try {
      const data = await api<CleaningDetail>(itemUrl(commentItem), {
        method: 'PATCH',
        body: { comment: commentText, version: commentItem.version },
      })
      applyDetail(data)
      setCommentItem(null)
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else {
          setCommentError(error.message)
          if (error.status === 409) {
            setCommentItem(null)
            handleError(error)
          }
        }
      } else {
        toast.push('Нет связи, изменение не сохранено', 'error')
      }
    } finally {
      setCommentSaving(false)
    }
  }

  async function doComplete() {
    if (completing) return
    setCompleting(true)
    try {
      const data = await api<CleaningDetail>(completeUrl, {
        method: 'POST',
        body: { version: detail.version },
      })
      applyDetail(data)
      setConfirmComplete(false)
      toast.push('Уборка завершена', 'success')
    } catch (error) {
      handleError(error)
      setConfirmComplete(false)
    } finally {
      setCompleting(false)
    }
  }

  function onCompleteClick() {
    if (!detail.can_complete || busy) return
    if (missingCount > 0) setConfirmComplete(true)
    else void doComplete()
  }

  return (
    <div className="space-y-4">
      <section className="card overflow-hidden">
        <div className="bg-gradient-to-br from-brand-700 via-brand-700 to-brand-800 p-5 text-white">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-xs font-semibold uppercase tracking-[0.16em] text-brand-100">
                {detail.is_today ? 'Сегодня' : 'Уборка'}
              </p>
              <h2 className="mt-1 text-3xl font-extrabold tracking-tight">{detail.date_label}</h2>
              <p className="mt-0.5 text-sm text-brand-100">
                {weekdayLabel(detail.date)} · {detail.start_time}
              </p>
              <p className="mt-1 text-sm text-brand-100">
                Место: {detail.place}
                {detail.template_name ? ` · ${detail.template_name}` : ''}
              </p>
            </div>
            <StatusChipDark status={detail.status} label={detail.status_label} />
          </div>
          <p className="mt-5 text-2xl font-bold">
            выполнено {detail.counts.done} из {detail.counts.total}
          </p>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-white/20" aria-hidden="true">
            <div className="h-full rounded-full bg-white transition-all" style={{ width: `${percent}%` }} />
          </div>
          {detail.executor && (
            <p className="mt-3 text-sm text-brand-100">Исполнитель: {detail.executor.name}</p>
          )}
          {!detail.executor && detail.status !== 'cancelled' && (
            <p className="mt-3 text-sm text-brand-100">Исполнитель не назначен</p>
          )}
        </div>
        {detail.completed_label && (
          <div className="border-t border-slate-200 bg-white px-5 py-3.5 text-sm font-semibold text-slate-700">
            {detail.completed_label}
          </div>
        )}
      </section>

      {(detail.can_correct || detail.can_edit) && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {detail.can_correct && !correcting && (
            <button type="button" className="btn-secondary btn-sm" onClick={() => setCorrecting(true)}>
              Исправить
            </button>
          )}
          {detail.can_correct && correcting && (
            <>
              <p className="text-sm font-medium text-amber-700">Режим исправления</p>
              <button type="button" className="btn-primary btn-sm" onClick={() => setCorrecting(false)}>
                Готово
              </button>
            </>
          )}
          {detail.can_edit && <p className="text-xs text-slate-500">Изменения сохраняются сразу</p>}
        </div>
      )}

      {detail.items.length === 0 && (
        <div className="card p-6 text-center text-sm text-slate-500">
          {detail.checklist_created_at === null
            ? 'Чек-лист будет создан в день уборки.'
            : 'В чек-листе пока нет пунктов.'}
        </div>
      )}

      {detail.zones.map((zone) => (
        <section key={zone.name} className="card p-4">
          <h3 className="px-1 text-sm font-bold uppercase tracking-wide text-slate-500">{zone.name}</h3>
          <div className="mt-1 divide-y divide-slate-100">
            {zone.items.map((item) => (
              <div key={item.id} className="flex items-start gap-3 py-3.5">
                <button
                  type="button"
                  role="checkbox"
                  aria-checked={item.is_checked}
                  aria-label={`${item.item_name}: ${item.is_checked ? 'выполнено' : 'не выполнено'}`}
                  disabled={!editable || busy}
                  onClick={() => void toggleItem(item)}
                  className={
                    'mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border-2 transition ' +
                    (item.is_checked
                      ? 'border-brand-700 bg-brand-700 text-white'
                      : 'border-slate-300 bg-white text-transparent') +
                    (editable && !busy ? ' cursor-pointer hover:border-brand-500' : ' cursor-default') +
                    (pendingItemId === item.id ? ' opacity-60' : '')
                  }
                >
                  <CheckIcon className="h-4 w-4" strokeWidth={3} />
                </button>
                <div className="min-w-0 flex-1">
                  <p
                    className={
                      'break-words text-[15px] font-medium leading-snug ' +
                      (item.is_checked ? 'text-slate-900' : 'text-slate-700')
                    }
                  >
                    {item.item_name}
                  </p>
                  {item.checked_label && (
                    <p className="mt-1 text-xs text-slate-500">{item.checked_label}</p>
                  )}
                  {item.corrected_label && (
                    <p className="mt-1 text-xs font-semibold text-amber-700">{item.corrected_label}</p>
                  )}
                  {item.comment && (
                    <p className="mt-2 whitespace-pre-wrap break-words rounded-xl bg-slate-50 px-3 py-2 text-sm leading-relaxed text-slate-700">
                      {item.comment}
                    </p>
                  )}
                  {editable && (
                    <button
                      type="button"
                      className="mt-2 text-xs font-semibold text-brand-700 hover:text-brand-900 disabled:opacity-50"
                      disabled={busy}
                      onClick={() => openComment(item)}
                    >
                      {item.comment ? 'Изменить комментарий' : 'Добавить комментарий'}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </section>
      ))}

      {detail.can_complete && (
        <button type="button" className="btn-primary w-full py-3.5 text-base" disabled={busy} onClick={onCompleteClick}>
          {completing ? 'Завершаем…' : 'Уборка завершена'}
        </button>
      )}

      <ConfirmDialog
        open={confirmComplete}
        title="Завершить уборку?"
        message={`Не отмечено пунктов: ${missingCount}. Завершить?`}
        confirmLabel="Да"
        cancelLabel="Отмена"
        onConfirm={() => void doComplete()}
        onCancel={() => setConfirmComplete(false)}
        isPending={completing}
      />

      <Dialog
        open={commentItem !== null}
        title="Комментарий к пункту"
        onClose={() => {
          if (!commentSaving) setCommentItem(null)
        }}
        footer={
          <>
            <button
              type="button"
              className="btn-secondary flex-1"
              disabled={commentSaving}
              onClick={() => setCommentItem(null)}
            >
              Отмена
            </button>
            <button
              type="button"
              className="btn-primary flex-1"
              disabled={commentSaving}
              onClick={() => void saveComment()}
            >
              {commentSaving ? 'Сохраняем…' : 'Сохранить'}
            </button>
          </>
        }
      >
        <p className="text-sm text-slate-500">{commentItem?.item_name}</p>
        <label className="label mt-3" htmlFor="item-comment">
          Комментарий
        </label>
        <textarea
          id="item-comment"
          className="input min-h-[110px] resize-y"
          value={commentText}
          maxLength={300}
          onChange={(event) => {
            setCommentText(event.target.value)
            if (commentError) setCommentError(null)
          }}
          placeholder="Например: полка занята, не разобрали"
        />
        <div className="mt-1 flex items-center justify-between gap-2">
          <FieldError message={commentError} />
          <span className="ml-auto shrink-0 text-xs text-slate-400">{commentText.length} / 300</span>
        </div>
        <p className="mt-2 text-xs text-slate-500">Оставьте поле пустым, чтобы удалить комментарий.</p>
      </Dialog>
    </div>
  )
}

function StatusChipDark({ status, label }: { status: string; label: string }) {
  const style =
    status === 'completed'
      ? 'bg-white/20 text-white'
      : status === 'not_done'
        ? 'bg-rose-500/80 text-white'
        : status === 'cancelled'
          ? 'bg-white/20 text-white'
          : 'bg-white/15 text-white'
  return <span className={'chip shrink-0 ' + style}>{label}</span>
}
