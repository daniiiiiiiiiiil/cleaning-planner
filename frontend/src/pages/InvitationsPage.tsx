import { useState } from 'react'
import { api } from '../lib/api'
import { copyToClipboard } from '../lib/clipboard'
import { useMeQuery } from '../lib/queries'
import { useMutationError } from '../lib/useMutationError'
import { useToast } from '../components/Toast'
import { CopyIcon } from '../components/Icons'
import { Dialog, ErrorCard, PageShell, Spinner } from '../components/ui'

type InviteType = 'employee' | 'cleaning_responsible' | 'executor'

const TYPE_TITLES: Record<InviteType, string> = {
  employee: 'Сотрудник',
  cleaning_responsible: 'Ответственный за уборку',
  executor: 'Исполнитель (уборщик)',
}

const TYPE_HINTS: Record<InviteType, string> = {
  employee: 'Обычный сотрудник без особых ролей. После регистрации в боте сразу получает доступ к сайту.',
  cleaning_responsible: 'Роль «Ответственный за уборку» назначится автоматически. Ссылку создаёт только ответственный за уборку.',
  executor: 'Ссылка ведёт в бота: исполнитель нажмёт Start и введёт имя. Доступа в веб-приложение нет.',
}

export function InvitationsPage() {
  const meQuery = useMeQuery()
  const me = meQuery.data
  const handleError = useMutationError()
  const toast = useToast()
  const [inviteType, setInviteType] = useState<InviteType>('employee')
  const [pending, setPending] = useState(false)
  const [inviteUrl, setInviteUrl] = useState<string | null>(null)
  const [inviteKind, setInviteKind] = useState<InviteType>('employee')
  const [copied, setCopied] = useState(false)

  if (!me) return <Spinner />
  if (!me.has_any_special) {
    return (
      <PageShell title="Приглашения">
        <ErrorCard text="Доступно только обладателю особой роли." />
      </PageShell>
    )
  }

  const canInviteCleaning = me.is_cleaning_responsible === true

  async function createInvite() {
    if (pending) return
    setPending(true)
    try {
      const result = await api<{ url: string }>('/users/invitations', {
        method: 'POST',
        body: { invite_type: inviteType },
      })
      setInviteUrl(result.url)
      setInviteKind(inviteType)
      setCopied(false)
    } catch (error) {
      handleError(error)
    } finally {
      setPending(false)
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

  return (
    <PageShell
      title="Приглашения"
      subtitle="Ссылка ведёт в Telegram-бота. Она одноразовая и действует 7 дней."
    >
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(280px,0.7fr)]">
        <section className="card p-5">
          <h2 className="section-title">Кого приглашаем?</h2>
          <p className="mt-1.5 text-sm leading-relaxed text-slate-500">
            Человек откроет ссылку, нажмёт Start и введёт имя и фамилию в боте. После этого он
            появится в «Людях» с нужной ролью, а бот пришлёт ему адрес сайта.
          </p>
          <div className="mt-4 space-y-2" role="radiogroup" aria-label="Тип приглашения">
            {(Object.keys(TYPE_TITLES) as InviteType[]).map((type) => {
              const disabled = type !== 'employee' && !canInviteCleaning
              return (
                <label
                  key={type}
                  className={
                    'flex items-start gap-3 rounded-xl border border-[#e5e7eb] p-3.5 text-sm transition ' +
                    (inviteType === type ? 'bg-[#f8f9fa]' : 'bg-white') +
                    (disabled ? ' cursor-not-allowed opacity-55' : ' cursor-pointer')
                  }
                >
                  <input
                    type="radio"
                    name="invite-type"
                    className="mt-1 accent-black"
                    value={type}
                    disabled={disabled}
                    checked={inviteType === type}
                    onChange={() => setInviteType(type)}
                  />
                  <span>
                    <span className="block font-semibold text-ink">{TYPE_TITLES[type]}</span>
                    <span className="mt-0.5 block text-xs leading-relaxed text-slate-500">{TYPE_HINTS[type]}</span>
                    {disabled && (
                      <span className="mt-1 block text-xs text-slate-400">Доступно только ответственному за уборку.</span>
                    )}
                  </span>
                </label>
              )
            })}
          </div>
          <button
            type="button"
            className="btn-primary mt-5 w-full"
            disabled={pending || (inviteType !== 'employee' && !canInviteCleaning)}
            onClick={() => void createInvite()}
          >
            {pending ? 'Готовим ссылку…' : 'Создать ссылку в боте'}
          </button>
        </section>

        <section className="card p-5">
          <h2 className="section-title">Как это работает</h2>
          <ol className="mt-3 space-y-3 text-sm leading-relaxed text-slate-600">
            <li><span className="font-semibold text-ink">1.</span> Отправьте ссылку будущему сотруднику.</li>
            <li><span className="font-semibold text-ink">2.</span> Он нажмёт Start в боте и введёт имя и фамилию.</li>
            <li><span className="font-semibold text-ink">3.</span> Бот подключится сразу и пришлёт адрес сайта.</li>
            <li><span className="font-semibold text-ink">4.</span> Человек появится в «Людях» с нужной ролью.</li>
          </ol>
          <p className="mt-4 rounded-lg bg-[#f8f9fa] px-3.5 py-3 text-xs leading-relaxed text-slate-500">
            Веб-ссылок для регистрации больше нет. Если ссылка использована или просрочена, бот
            ответит: «Приглашение больше не действует. Попросите новое».
          </p>
        </section>
      </div>

      <Dialog
        open={inviteUrl !== null}
        title={inviteKind === 'executor' ? 'Приглашение исполнителя' : `Приглашение: ${TYPE_TITLES[inviteKind].toLowerCase()}`}
        onClose={() => setInviteUrl(null)}
        footer={
          <>
            <button type="button" className="btn-secondary flex-1" onClick={() => setInviteUrl(null)}>
              Закрыть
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
            : 'Отправьте ссылку в Telegram. Человек нажмёт Start, введёт имя и фамилию — бот сразу подключит его и пришлёт адрес сайта. Ссылка одноразовая, действует 7 дней.'}
        </p>
        <div className="mt-3 break-all rounded-lg bg-[#f5f5f5] p-3 font-mono text-xs leading-relaxed text-slate-700">
          {inviteUrl}
        </div>
      </Dialog>
    </PageShell>
  )
}
