import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api } from '../lib/api'
import type { TemplateResponse, TemplateSummary } from '../lib/types'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { ConfirmDialog, Dialog, ErrorCard, FieldError, PageShell, Spinner } from '../components/ui'
import { ReminderSettingsPanel } from './ReminderSettingsPage'
import {
  ArrowDownIcon,
  ArrowUpIcon,
  ClockIcon,
  PencilIcon,
  PlusIcon,
  TrashIcon,
} from '../components/Icons'

type NameDialogState = {
  type: 'addTemplate' | 'renameTemplate' | 'addZone' | 'renameZone' | 'addItem' | 'renameItem'
  title: string
  label: string
  initial: string
  placeholder: string
  zoneId?: number
  zoneName?: string
  itemId?: number
}

type DeleteState = {
  type: 'zone' | 'item'
  id: number
  name: string
  zoneName?: string
}

export function TemplatePage() {
  const queryClient = useQueryClient()
  const toast = useToast()
  const handleError = useMutationError()
  const [dialog, setDialog] = useState<NameDialogState | null>(null)
  const [name, setName] = useState('')
  const [fieldError, setFieldError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [deleteState, setDeleteState] = useState<DeleteState | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [reorderKey, setReorderKey] = useState<string | null>(null)
  const [selectedTemplateId, setSelectedTemplateId] = useState<number | null>(null)
  const [reminderOpen, setReminderOpen] = useState(false)

  const templatesQuery = useQuery<{ items: TemplateSummary[] }>({
    queryKey: ['templates'],
    queryFn: () => api<{ items: TemplateSummary[] }>('/templates'),
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })
  const templates = templatesQuery.data?.items ?? []
  useEffect(() => {
    if (selectedTemplateId === null && templates.length > 0) {
      setSelectedTemplateId(templates[0].id)
    } else if (
      selectedTemplateId !== null &&
      templates.length > 0 &&
      !templates.some((item) => item.id === selectedTemplateId)
    ) {
      setSelectedTemplateId(templates[0].id)
    }
  }, [templates, selectedTemplateId])

  const templateQuery = useQuery<TemplateResponse>({
    queryKey: ['template', selectedTemplateId],
    queryFn: () => api<TemplateResponse>(`/template?template_id=${selectedTemplateId}`),
    enabled: selectedTemplateId !== null,
    refetchInterval: 5000,
    refetchIntervalInBackground: true,
  })
  const template = templateQuery.data

  if (selectedTemplateId === null || templateQuery.isLoading) {
    return (
      <PageShell title="Шаблон" backFallback="/">
        <Spinner />
      </PageShell>
    )
  }
  if (templateQuery.isError || !template) {
    return (
      <PageShell title="Шаблон" backFallback="/">
        <ErrorCard
          text={
            templateQuery.error instanceof ApiError
              ? templateQuery.error.message
              : 'Не удалось загрузить шаблон.'
          }
        />
      </PageShell>
    )
  }

  const busy = saving || deleting || reorderKey !== null

  function openDialog(state: NameDialogState) {
    setDialog(state)
    setName(state.initial)
    setFieldError(null)
  }

  function openAddZone() {
    openDialog({
      type: 'addZone',
      title: 'Новая зона',
      label: 'Название зоны',
      initial: '',
      placeholder: 'Например: Кухня',
    })
  }

  function openAddTemplate() {
    openDialog({
      type: 'addTemplate',
      title: 'Новый шаблон',
      label: 'Название шаблона',
      initial: '',
      placeholder: 'Например: Генеральная уборка',
    })
  }

  function openRenameTemplate() {
    if (!template) return
    openDialog({
      type: 'renameTemplate',
      title: 'Переименовать шаблон',
      label: 'Название шаблона',
      initial: template.name,
      placeholder: 'Название шаблона',
    })
  }

  function openRenameZone(zoneId: number, currentName: string) {
    openDialog({
      type: 'renameZone',
      title: 'Переименовать зону',
      label: 'Название зоны',
      initial: currentName,
      placeholder: 'Название зоны',
      zoneId,
    })
  }

  function openAddItem(zoneId: number, zoneName: string) {
    openDialog({
      type: 'addItem',
      title: 'Новый пункт',
      label: 'Название пункта',
      initial: '',
      placeholder: 'Например: Протереть столешницу',
      zoneId,
      zoneName,
    })
  }

  function openRenameItem(itemId: number, currentName: string, zoneName: string) {
    openDialog({
      type: 'renameItem',
      title: 'Переименовать пункт',
      label: 'Название пункта',
      initial: currentName,
      placeholder: 'Название пункта',
      itemId,
      zoneName,
    })
  }

  async function saveDialog(event: FormEvent) {
    event.preventDefault()
    if (!template || !dialog || saving) return
    setSaving(true)
    setFieldError(null)
    try {
      let data: TemplateResponse
      if (dialog.type === 'addTemplate') {
        data = await api<TemplateResponse>('/templates', {
          method: 'POST',
          body: { name },
        })
        queryClient.setQueryData(['template', data.id], data)
        setSelectedTemplateId(data.id)
        void queryClient.invalidateQueries({ queryKey: ['templates'] })
        setDialog(null)
        return
      } else if (dialog.type === 'renameTemplate') {
        data = await api<TemplateResponse>(`/templates/${template.id}`, {
          method: 'PATCH',
          body: { name, version: template.version },
        })
        queryClient.setQueryData(['template', template.id], data)
        void queryClient.invalidateQueries({ queryKey: ['templates'] })
        setDialog(null)
        return
      } else if (dialog.type === 'addZone') {
        data = await api('/template/zones', {
          method: 'POST',
          body: { name, version: template.version, template_id: template.id },
        })
      } else if (dialog.type === 'renameZone') {
        data = await api(`/template/zones/${dialog.zoneId}`, {
          method: 'PATCH',
          body: { name, version: template.version },
        })
      } else if (dialog.type === 'addItem') {
        data = await api(`/template/zones/${dialog.zoneId}/items`, {
          method: 'POST',
          body: { name, version: template.version },
        })
      } else {
        data = await api(`/template/items/${dialog.itemId}`, {
          method: 'PATCH',
          body: { name, version: template.version },
        })
      }
      queryClient.setQueryData(['template', template.id], data)
      void queryClient.invalidateQueries({ queryKey: ['templates'] })
      setDialog(null)
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.network) {
          toast.push('Нет связи, изменение не сохранено', 'error')
        } else if (error.status === 409) {
          setDialog(null)
          handleError(error)
        } else {
          setFieldError(error.message)
        }
      } else {
        handleError(error)
      }
    } finally {
      setSaving(false)
    }
  }

  async function confirmDelete() {
    if (!template || !deleteState || deleting) return
    setDeleting(true)
    try {
      const url =
        deleteState.type === 'zone'
          ? `/template/zones/${deleteState.id}?version=${template.version}`
          : `/template/items/${deleteState.id}?version=${template.version}`
      const data = await api<TemplateResponse>(url, { method: 'DELETE' })
      queryClient.setQueryData(['template', template.id], data)
      void queryClient.invalidateQueries({ queryKey: ['templates'] })
      setDeleteState(null)
    } catch (error) {
      handleError(error)
      setDeleteState(null)
    } finally {
      setDeleting(false)
    }
  }

  async function moveZone(index: number, delta: number) {
    if (!template || busy) return
    const target = index + delta
    if (target < 0 || target >= template.zones.length) return
    const ids = template.zones.map((zone) => zone.id)
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    setReorderKey(`zone:${index}`)
    try {
      const data = await api<TemplateResponse>('/template/zones/reorder', {
        method: 'POST',
        body: { ids, version: template.version, template_id: template.id },
      })
      queryClient.setQueryData(['template', template.id], data)
    } catch (error) {
      handleError(error)
    } finally {
      setReorderKey(null)
    }
  }

  async function moveItem(zoneId: number, items: { id: number }[], index: number, delta: number) {
    if (!template || busy) return
    const target = index + delta
    if (target < 0 || target >= items.length) return
    const ids = items.map((item) => item.id)
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    setReorderKey(`item:${items[index].id}`)
    try {
      const data = await api<TemplateResponse>(`/template/zones/${zoneId}/items/reorder`, {
        method: 'POST',
        body: { ids, version: template.version },
      })
      queryClient.setQueryData(['template', template.id], data)
    } catch (error) {
      handleError(error)
    } finally {
      setReorderKey(null)
    }
  }

  return (
    <PageShell
      title="Шаблон"
      backFallback="/"
      subtitle="Шаблонов может быть несколько. Правки не меняют уже созданные чек-листы."
      right={
        <div className="flex flex-wrap justify-end gap-2">
          <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={() => setReminderOpen(true)}>
            <ClockIcon className="h-4 w-4" />
            Напоминание
          </button>
          <button type="button" className="btn-primary btn-sm" disabled={busy} onClick={openAddZone}>
            <PlusIcon className="h-4 w-4" />
            Добавить
          </button>
        </div>
      }
    >
      <section className="card mb-4 p-4">
        <label className="label" htmlFor="template-select">
          Шаблон уборки
        </label>
        <select
          id="template-select"
          className="input"
          value={String(template.id)}
          disabled={busy}
          onChange={(event) => setSelectedTemplateId(Number(event.target.value))}
        >
          {templates.map((item) => (
            <option key={item.id} value={String(item.id)}>
              {item.name} · {item.total_items} пунктов
            </option>
          ))}
        </select>
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={openRenameTemplate}>
            <PencilIcon className="h-3.5 w-3.5" />
            Переименовать
          </button>
          <button type="button" className="btn-secondary btn-sm" disabled={busy} onClick={openAddTemplate}>
            <PlusIcon className="h-4 w-4" />
            Новый шаблон
          </button>
        </div>
      </section>

      {template.zones.length === 0 ? (
        <section className="card p-6 text-center">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-brand-50 text-brand-700">
            <PlusIcon className="h-6 w-6" />
          </div>
          <h2 className="mt-4 text-xl font-semibold tracking-[-0.02em] text-ink">
            Сначала добавьте в шаблон хотя бы один пункт
          </h2>
          <p className="mx-auto mt-1.5 max-w-sm text-sm leading-relaxed text-slate-500">
            Добавьте первую зону и пункты. Без пунктов назначить уборку по этому шаблону нельзя.
          </p>
          <button type="button" className="btn-primary mt-5 w-full" onClick={openAddZone}>
            Добавить зону
          </button>
        </section>
      ) : (
        <div className="space-y-4">
          {template.is_empty && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm font-medium text-amber-900" role="status">
              Сначала добавьте в шаблон хотя бы один пункт
            </div>
          )}
          {template.zones.map((zone, zoneIndex) => (
            <section key={zone.id} className="card p-4">
              <div className="flex items-start justify-between gap-2">
                <h2 className="min-w-0 break-words text-lg font-bold leading-snug text-slate-900">{zone.name}</h2>
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Переместить зону выше"
                  title="Выше"
                  disabled={busy || zoneIndex === 0}
                  onClick={() => void moveZone(zoneIndex, -1)}
                >
                  <ArrowUpIcon className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Переместить зону ниже"
                  title="Ниже"
                  disabled={busy || zoneIndex === template.zones.length - 1}
                  onClick={() => void moveZone(zoneIndex, 1)}
                >
                  <ArrowDownIcon className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  className="btn-ghost btn-sm"
                  disabled={busy}
                  onClick={() => openRenameZone(zone.id, zone.name)}
                >
                  <PencilIcon className="h-3.5 w-3.5" />
                  Изменить
                </button>
                <button
                  type="button"
                  className="btn-ghost btn-sm text-rose-600"
                  disabled={busy}
                  onClick={() => setDeleteState({ type: 'zone', id: zone.id, name: zone.name })}
                >
                  <TrashIcon className="h-3.5 w-3.5" />
                  Удалить
                </button>
              </div>

              <div className="mt-3 divide-y divide-slate-100 border-t border-slate-100">
                {zone.items.map((item, itemIndex) => (
                  <div key={item.id} className="py-3">
                    <p className="break-words text-[15px] font-medium leading-snug text-slate-800">{item.name}</p>
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        className="icon-btn h-8 min-w-8"
                        aria-label="Переместить пункт выше"
                        title="Выше"
                        disabled={busy || itemIndex === 0}
                        onClick={() => void moveItem(zone.id, zone.items, itemIndex, -1)}
                      >
                        <ArrowUpIcon className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        className="icon-btn h-8 min-w-8"
                        aria-label="Переместить пункт ниже"
                        title="Ниже"
                        disabled={busy || itemIndex === zone.items.length - 1}
                        onClick={() => void moveItem(zone.id, zone.items, itemIndex, 1)}
                      >
                        <ArrowDownIcon className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        className="btn-ghost btn-sm min-h-[32px] px-2"
                        disabled={busy}
                        onClick={() => openRenameItem(item.id, item.name, zone.name)}
                      >
                        Изменить
                      </button>
                      <button
                        type="button"
                        className="btn-ghost btn-sm min-h-[32px] px-2 text-rose-600"
                        disabled={busy}
                        onClick={() =>
                          setDeleteState({ type: 'item', id: item.id, name: item.name, zoneName: zone.name })
                        }
                      >
                        Удалить
                      </button>
                    </div>
                  </div>
                ))}
                {zone.items.length === 0 && (
                  <p className="py-3 text-sm text-slate-400">В зоне пока нет пунктов.</p>
                )}
              </div>
              <button
                type="button"
                className="btn-secondary btn-sm mt-3 w-full"
                disabled={busy}
                onClick={() => openAddItem(zone.id, zone.name)}
              >
                <PlusIcon className="h-4 w-4" />
                Добавить пункт
              </button>
            </section>
          ))}
          <button type="button" className="btn-secondary w-full" disabled={busy} onClick={openAddZone}>
            <PlusIcon className="h-4 w-4" />
            Добавить зону
          </button>
        </div>
      )}

      <Dialog
        open={dialog !== null}
        title={dialog?.title ?? ''}
        onClose={() => {
          if (!saving) setDialog(null)
        }}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" disabled={saving} onClick={() => setDialog(null)}>
              Отмена
            </button>
            <button type="submit" form="template-name-form" className="btn-primary flex-1" disabled={saving}>
              {saving ? 'Сохраняем…' : 'Сохранить'}
            </button>
          </>
        }
      >
        {dialog?.zoneName && dialog.type === 'addItem' && (
          <p className="mb-3 text-sm text-slate-500">
            Зона: <span className="font-medium text-slate-700">{dialog.zoneName}</span>
          </p>
        )}
        {dialog?.zoneName && dialog.type === 'renameItem' && (
          <p className="mb-3 text-sm text-slate-500">
            Зона: <span className="font-medium text-slate-700">{dialog.zoneName}</span>
          </p>
        )}
        <form id="template-name-form" onSubmit={saveDialog} noValidate>
          <label className="label" htmlFor="template-name">
            {dialog?.label}
          </label>
          <input
            id="template-name"
            className="input"
            value={name}
            autoFocus
            placeholder={dialog?.placeholder}
            onChange={(event) => {
              setName(event.target.value)
              if (fieldError) setFieldError(null)
            }}
          />
          <FieldError message={fieldError} />
          <p className="mt-1.5 text-xs text-slate-500">
            {dialog?.type === 'addItem' || dialog?.type === 'renameItem'
              ? 'От 2 до 100 символов, без повторов в зоне.'
              : dialog?.type === 'addTemplate' || dialog?.type === 'renameTemplate'
                ? 'От 2 до 50 символов, без повторов среди шаблонов.'
                : 'От 2 до 50 символов, без повторов в шаблоне.'}
          </p>
        </form>
      </Dialog>

      <ConfirmDialog
        open={deleteState !== null}
        title={deleteState?.type === 'zone' ? 'Удалить зону?' : 'Удалить пункт?'}
        message={
          deleteState?.type === 'zone' ? (
            <>
              Зона <span className="font-semibold text-slate-800">«{deleteState?.name}»</span> и все её пункты
              исчезнут из шаблона. Уже созданные чек-листы не изменятся.
            </>
          ) : (
            <>
              Пункт <span className="font-semibold text-slate-800">«{deleteState?.name}»</span> исчезнет из
              шаблона. Уже созданные чек-листы не изменятся.
            </>
          )
        }
        confirmLabel="Да"
        cancelLabel="Отмена"
        danger
        isPending={deleting}
        onCancel={() => setDeleteState(null)}
        onConfirm={() => void confirmDelete()}
      />
      <Dialog
        open={reminderOpen}
        title={`Напоминание · ${template.name}`}
        size="lg"
        onClose={() => setReminderOpen(false)}
      >
        <ReminderSettingsPanel templateId={template.id} embedded />
      </Dialog>
    </PageShell>
  )
}
