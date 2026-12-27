import { useEffect, useState } from 'react'
import { BookOpen, RefreshCw } from 'lucide-react'
import { Modal } from './Panels'
import {
  request,
  useApp,
  type Detail,
  type ProfileAnchorRole,
  type ProfilePurpose,
  type ProfileRole,
} from './model'

type Choice = { role: ProfileRole | ''; kind: string }
type Slot = NonNullable<Detail['slots']>[number]
const purposes: Record<ProfilePurpose, string> = {
  planned: 'Плановые сведения',
  actual: 'Фактическое выполнение',
  normative: 'Нормативные требования',
  mixed: 'Смешанные подтверждённые сведения',
  general: 'Общие сведения',
}
const roles: Record<ProfileRole, string> = {
  planned: 'Плановые сведения',
  actual: 'Фактические сведения',
  normative: 'Нормативное требование',
  contract_party: 'Сторона / реквизит основного договора',
  contract_total: 'Общая сумма основного договора (не цена работ)',
  organization: 'Карточка собственной организации',
  manual: 'Оставить для ручного заполнения',
}
const sourceKinds: Record<Exclude<ProfileRole, 'manual'>, string[]> = {
  planned: ['estimate', 'design', 'schedule'],
  actual: ['journal', 'protocol', 'scheme'],
  normative: ['standard'],
  contract_party: ['contract'],
  contract_total: ['contract'],
  organization: ['card'],
}
const scopeOf = (role: ProfileRole) =>
  role === 'manual'
    ? null
    : role === 'normative'
      ? 'knowledge'
      : role === 'organization'
        ? 'organization'
        : 'project'
const entityKeys = ['Работы', 'Материал', 'Конструкция', 'Участок', 'Опора', 'Фундамент', 'Партия']
const workKeys = [...entityKeys, 'Объём', 'Единица', 'Оси', 'Отметка']
const parties = [
  'Договор',
  'Объект',
  'Генподрядчик',
  'Заказчик',
  'Застройщик',
  'Технический заказчик',
  'Проектировщик',
  'Подрядчик',
  'Субподрядчик',
  'Поставщик',
]
const isAnchorRole = (role: string): role is ProfileAnchorRole =>
  ['planned', 'actual', 'normative'].includes(role)

function allowedKinds(key: string, role: Exclude<ProfileRole, 'manual'>) {
  if (role === 'planned') {
    if (workKeys.includes(key) || ['Чертёж', 'Редакция', 'Лист'].includes(key)) return sourceKinds[role]
    return ['Сумма', 'Цена за единицу'].includes(key) ? ['estimate'] : []
  }
  if (role === 'actual')
    return [...workKeys, 'Дата работ', 'Партия', 'Протокол', 'Исполнительная схема'].includes(key)
      ? sourceKinds[role]
      : []
  if (role === 'normative') return key === 'Требуется' ? sourceKinds[role] : []
  if (role === 'contract_party') return parties.includes(key) ? sourceKinds[role] : []
  if (role === 'contract_total') return key === 'Сумма' ? sourceKinds[role] : []
  return [...parties.filter((k) => !['Договор', 'Объект'].includes(k)), 'Контакты', 'Реквизиты'].includes(key)
    ? sourceKinds[role]
    : []
}
function allowedRoles(slots: Slot[], purpose: string) {
  if (slots.some((s) => !s.key)) return ['manual'] as ProfileRole[]
  const key = slots[0].key
  return (Object.keys(roles) as ProfileRole[]).filter((role) => {
    if (role === 'manual') return true
    if (isAnchorRole(purpose) && isAnchorRole(role) && role !== purpose && role !== 'normative') return false
    return allowedKinds(key, role).length > 0
  })
}
function byKey(doc?: Detail) {
  const groups: Record<string, Slot[]> = Object.create(null)
  for (const slot of doc?.slots || []) {
    const key = slot.key || slot.label
    ;(groups[key] ||= []).push(slot)
  }
  return groups
}

/** The server validates the original bytes, actual coordinates and semantic rules. */
export function FormProfileEditor({ id }: { id: string }) {
  const { p, base, state, save, close, tell, busy } = useApp()
  const [doc, setDoc] = useState<Detail>()
  const [pinnedVersion, setPinnedVersion] = useState(p.version)
  const [purpose, setPurpose] = useState<ProfilePurpose | ''>('')
  const [anchorRole, setAnchorRole] = useState<ProfileAnchorRole | ''>('')
  const [anchorKind, setAnchorKind] = useState('')
  const [anchorKey, setAnchorKey] = useState('')
  const [choices, setChoices] = useState<Record<string, Choice>>({})
  const [pending, setPending] = useState(true)
  const [error, setError] = useState('')
  const [ack, setAck] = useState(false)
  const groups = byKey(doc)
  const entries = Object.entries(groups)
  const stale = p.version !== pinnedVersion || p.docs.find((d) => d.id === id)?.revision !== doc?.revision
  const current =
    doc?.formProfile && doc.formProfile.revision === doc.revision && doc.formProfile.digest === doc.digest
      ? doc.formProfile
      : undefined
  const eligible =
    doc?.status === 'confirmed' &&
    doc.kind === 'custom_form' &&
    /\.docx$/i.test(doc.name) &&
    entries.length > 0
  const disabled = pending || busy || !eligible || stale
  const volumeNeedsUnit = Boolean(
    choices['Объём']?.role &&
    choices['Объём'].role !== 'manual' &&
    (choices['Объём'].role !== choices['Единица']?.role ||
      choices['Объём'].kind !== choices['Единица']?.kind),
  )
  const valid = Boolean(
    eligible &&
    purpose &&
    anchorRole &&
    anchorKind &&
    anchorKey &&
    !volumeNeedsUnit &&
    entries.every(([key, slots]) => {
      const choice = choices[key]
      return (
        choice?.role &&
        allowedRoles(slots, purpose).includes(choice.role) &&
        (choice.role === 'manual' || allowedKinds(key, choice.role).includes(choice.kind))
      )
    }),
  )
  const assigned = entries.filter(([key]) => {
    const c = choices[key]
    return c?.role && (c.role === 'manual' || c.kind)
  }).length

  function initialize(d: Detail, version: number) {
    setDoc(d)
    setPinnedVersion(version)
    setAck(false)
    const approved =
      d.formProfile?.revision === d.revision && d.formProfile?.digest === d.digest ? d.formProfile : undefined
    setPurpose(approved?.purpose || '')
    setAnchorRole(approved?.anchor.role || '')
    setAnchorKind(approved?.anchor.kind || '')
    setAnchorKey(approved?.anchor.key || '')
    const initial: Record<string, Choice> = Object.create(null)
    for (const [key, slots] of Object.entries(byKey(d))) {
      const rule = approved?.fields[key]
      initial[key] = rule
        ? { role: rule.role, kind: rule.kind || '' }
        : { role: slots.some((s) => !s.key) ? 'manual' : '', kind: '' }
    }
    setChoices(initial)
  }

  useEffect(() => {
    let alive = true
    request(base + '/docs/' + encodeURIComponent(id))
      .then((d: Detail) => {
        if (alive) initialize(d, p.version)
      })
      .catch((e: Error) => {
        if (alive) setError(e.message)
      })
      .finally(() => {
        if (alive) setPending(false)
      })
    return () => {
      alive = false
    }
  }, [base, id])

  async function refresh() {
    if (pending || busy) return
    setPending(true)
    setError('')
    setAck(false)
    try {
      const fresh = await save('@/workspace', undefined, 'GET')
      if (!fresh || fresh.project.id !== p.id) throw new Error('Активный проект изменился или недоступен.')
      const d: Detail = await request(base + '/docs/' + encodeURIComponent(id))
      initialize(d, fresh.project.version)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setPending(false)
    }
  }

  function choosePurpose(value: ProfilePurpose | '') {
    setPurpose(value)
    setAck(false)
    const next = isAnchorRole(value) ? value : ''
    setAnchorRole(next)
    setAnchorKind('')
    setChoices((old) =>
      Object.fromEntries(
        entries.map(([key, slots]) => [
          key,
          allowedRoles(slots, value).includes(old[key]?.role as ProfileRole)
            ? old[key]
            : { role: '', kind: '' },
        ]),
      ),
    )
  }

  function proposeFromAnchor() {
    if (!purpose || !anchorRole || !anchorKind || !anchorKey) return
    setAck(false)
    setChoices((old) => {
      const next = { ...old }
      for (const [key, slots] of entries) {
        if (next[key]?.role) continue // Never overwrite a deliberate choice.
        if (!allowedRoles(slots, purpose).includes(anchorRole)) continue
        if (!allowedKinds(key, anchorRole).includes(anchorKind)) continue
        if (key === 'Объём' && !groups['Единица']) continue
        next[key] = { role: anchorRole, kind: anchorKind }
      }
      return next
    })
  }

  return (
    <Modal title="Профиль формы">
      <form
        className="pad stack bases registry form-profile-editor"
        onSubmit={async (e) => {
          e.preventDefault()
          if (disabled || !valid || !ack || !doc || !purpose || !anchorRole) return
          setPending(true)
          setError('')
          try {
            const result = await save('/docs/' + encodeURIComponent(id) + '/form-profile', {
              version: doc.revision,
              projectVersion: pinnedVersion,
              purpose,
              anchor: { role: anchorRole, scope: scopeOf(anchorRole), kind: anchorKind, key: anchorKey },
              slots: entries.flatMap(([key, slots]) =>
                slots.map((slot) => {
                  const choice = choices[key]
                  return {
                    slot: slot.id,
                    role: choice.role,
                    scope: choice.role === 'manual' ? null : scopeOf(choice.role as ProfileRole),
                    kind: choice.role === 'manual' ? null : choice.kind,
                  }
                }),
              ),
            })
            if (result) {
              tell('Профиль подтверждён. Создана новая редакция формы.')
              close()
            } else {
              setError(
                'Сервер не подтвердил профиль. Проверьте назначения, действительность редакции и обновите данные перед повтором.',
              )
              setAck(false)
            }
          } finally {
            setPending(false)
          }
        }}
      >
        <p>
          Назначьте источники полей этого бланка один раз. Программа подставляет только подтверждённые
          сведения из выбранных видов источников. Неизвестные и неподтверждённые поля остаются пробелами;
          противоречия блокируют сборку. Произвольный текст и полномочия подписи не определяются этим
          профилем.
        </p>
        <button type="button" className="btn" disabled={pending || busy} onClick={refresh}>
          <RefreshCw size={16} /> Обновить редакцию и профиль
        </button>
        {error && (
          <div className="registry-error" role="alert">
            {error}
          </div>
        )}
        {!doc && pending && <p>Загрузка формы…</p>}
        {doc && (
          <>
            <section className="stack registry-section">
              <h3>
                <BookOpen size={18} /> {doc.name}
              </h3>
              <small>Редакция документа: {doc.revision}</small>
              <small>Версия проекта: {pinnedVersion}</small>
              <small>SHA-256 оригинала: {doc.digest || 'не представлен'}</small>
              {current && (
                <p role="status">Профиль подтверждён для этой редакции: {purposes[current.purpose]}.</p>
              )}
              {current && <small>Карта мест заполнения: SHA-256 {current.slotDigest}</small>}
              {doc.formProfile && !current && (
                <p className="notice issue">
                  Прежний профиль относится к другой редакции. Назначения нужно подтвердить заново.
                </p>
              )}
              {stale && (
                <p className="notice issue" role="alert">
                  Редакция или проект изменились. Обновите данные.
                </p>
              )}
              {!eligible && (
                <p className="notice issue">Нужен подтверждённый нестандартный бланк DOCX с картой полей.</p>
              )}
              <small>
                Смысловые ключи взяты из сохранённой карты полей. Чтобы изменить ключ, вернитесь к проверке
                документа, исправьте карту, подтвердите данные и откройте профиль новой редакции.
              </small>
              <button type="button" className="btn" onClick={close}>
                Вернуться к карте полей
              </button>
            </section>
            {eligible && (
              <>
                <section className="stack registry-section">
                  <h3>Назначение и запись-основание</h3>
                  <label>
                    Назначение формы
                    <select
                      value={purpose}
                      disabled={disabled}
                      onChange={(e) => choosePurpose(e.target.value as ProfilePurpose | '')}
                    >
                      <option value="">Выберите назначение</option>
                      {(Object.keys(purposes) as ProfilePurpose[]).map((k) => (
                        <option key={k} value={k}>
                          {purposes[k]}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Роль записи-основания
                    <select
                      value={anchorRole}
                      disabled={disabled || !purpose || isAnchorRole(purpose)}
                      onChange={(e) => {
                        setAnchorRole(e.target.value as ProfileAnchorRole | '')
                        setAnchorKind('')
                        setAck(false)
                      }}
                    >
                      <option value="">Выберите роль</option>
                      {(['planned', 'actual', 'normative'] as ProfileAnchorRole[]).map((r) => (
                        <option key={r} value={r}>
                          {roles[r]}
                        </option>
                      ))}
                    </select>
                  </label>
                  {anchorRole && <small>Область основания: {state.scopes[scopeOf(anchorRole)!]}</small>}
                  <label>
                    Вид записи-основания
                    <select
                      value={anchorKind}
                      disabled={disabled || !anchorRole}
                      onChange={(e) => {
                        setAnchorKind(e.target.value)
                        setAck(false)
                      }}
                    >
                      <option value="">Выберите вид документа</option>
                      {anchorRole &&
                        sourceKinds[anchorRole].map((k) => (
                          <option key={k} value={k}>
                            {state.kinds[k] || k}
                          </option>
                        ))}
                    </select>
                  </label>
                  <label>
                    Поле идентификации сущности
                    <select
                      value={anchorKey}
                      disabled={disabled}
                      onChange={(e) => {
                        setAnchorKey(e.target.value)
                        setAck(false)
                      }}
                    >
                      <option value="">Выберите смысловой ключ</option>
                      {entityKeys.map((key) => (
                        <option key={key}>{key}</option>
                      ))}
                    </select>
                  </label>
                  <small>
                    При поручении укажите эту сущность, например конкретный вид работ, материал или партию.
                    Сервер отдельно проверит однозначность и применимость записи.
                  </small>
                </section>
                <section className="stack registry-section">
                  <h3>
                    Смысловые поля · {assigned} из {entries.length}
                  </h3>
                  <button
                    type="button"
                    className="btn"
                    disabled={disabled || !purpose || !anchorRole || !anchorKind || !anchorKey}
                    onClick={proposeFromAnchor}
                  >
                    Предложить назначения по записи-основанию
                  </button>
                  <small>
                    Заполняет только свободные совместимые назначения, не меняет ваш выбор и не подтверждает профиль.
                    Поля с другими источниками нужно назначить отдельно.
                  </small>
                  {entries.map(([key, slots]) => {
                    const choice = choices[key] || { role: '', kind: '' }
                    const choicesForKey = allowedRoles(slots, purpose)
                    const kinds =
                      choice.role && choice.role !== 'manual' ? allowedKinds(key, choice.role) : []
                    return (
                      <div className="stack registry-form profile-field" key={key}>
                        <b>{key}</b>
                        {slots.map((slot) => (
                          <small key={slot.id}>
                            {slot.label} · {slot.ref} · {slot.id}
                          </small>
                        ))}
                        {slots.some((s) => !s.key) && (
                          <small>Неизвестная метка: только ручное заполнение.</small>
                        )}
                        <label>
                          Назначение поля «{key}»
                          <select
                            disabled={disabled || !purpose}
                            value={choice.role}
                            onChange={(e) => {
                              setChoices((old) => ({
                                ...old,
                                [key]: { role: e.target.value as ProfileRole | '', kind: '' },
                              }))
                              setAck(false)
                            }}
                          >
                            <option value="">Выберите назначение</option>
                            {choicesForKey.map((r) => (
                              <option key={r} value={r}>
                                {roles[r]}
                              </option>
                            ))}
                          </select>
                        </label>
                        {choice.role === 'manual' && (
                          <small>
                            Значение не подставляется; в неполном черновике будет выделенная метка для ручного
                            ввода.
                          </small>
                        )}
                        {choice.role && choice.role !== 'manual' && (
                          <>
                            <small>Область источника: {state.scopes[scopeOf(choice.role)!]}</small>
                            <label>
                              Вид источника поля «{key}»
                              <select
                                value={choice.kind}
                                disabled={disabled || !purpose}
                                onChange={(e) => {
                                  setChoices((old) => ({
                                    ...old,
                                    [key]: { role: choice.role, kind: e.target.value },
                                  }))
                                  setAck(false)
                                }}
                              >
                                <option value="">Выберите вид документа</option>
                                {kinds.map((k) => (
                                  <option key={k} value={k}>
                                    {state.kinds[k] || k}
                                  </option>
                                ))}
                              </select>
                            </label>
                          </>
                        )}
                      </div>
                    )
                  })}
                  {volumeNeedsUnit && (
                    <p className="notice issue" role="alert">
                      Для автоматического объёма назначьте поле «Единица» из того же вида и области источника.
                      Иначе оставьте объём вручную.
                    </p>
                  )}
                  <small>
                    Повторяющиеся смысловые ключи используют одно правило для всех физических мест.
                  </small>
                </section>
                <section className="stack registry-section">
                  <p className="notice">
                    Подтверждение создаёт новую редакцию формы и может сделать недоступными старые общие
                    привязки и ранее подготовленные Word. Оригинал DOCX при этом сохраняется.
                  </p>
                  <label className="profile-ack">
                    <input
                      type="checkbox"
                      checked={ack}
                      disabled={disabled || !valid}
                      onChange={(e) => setAck(e.target.checked)}
                    />
                    Подтверждаю назначения всех мест заполнения и создание новой редакции.
                  </label>
                  <button className="btn primary" disabled={disabled || !valid || !ack}>
                    Подтвердить профиль формы
                  </button>
                </section>
              </>
            )}
          </>
        )}
      </form>
    </Modal>
  )
}
