import { useState } from 'react'
import { BookOpen, Building2, Layers, Plus, ArrowRight, CheckCircle2, Clock3 } from 'lucide-react'
import { useApp } from './model'
import { Modal } from './Panels'

const bases = [
  { key: 'knowledge', icon: BookOpen, name: 'База знаний', help: 'ГОСТы, СНиПы, регламенты и формы документов' },
  {
    key: 'organization',
    icon: Building2,
    name: 'База организации',
    help: 'Приказы, реквизиты и бланки организации',
  },
  {
    key: 'project',
    icon: Layers,
    name: 'База проекта',
    help: 'Договоры, рабочая документация, сметы и журналы',
  },
]
export function Setup() {
  const { state, save, busy, open, go } = useApp()
  const [role, setRole] = useState(state.role)
  const field = (name: string, label: string, required = true) => (
    <label>
      {label}
      <input required={required} maxLength={100} name={name} />
    </label>
  )
  return (
    <Modal title="Настройка проекта">
      <form
        className="stack pad"
        onSubmit={async (e) => {
          e.preventDefault()
          const data = new FormData(e.currentTarget)
          const get = (k: string) => String(data.get(k) || '').trim()
          const parties = [
            { id: 'own', kind: role, name: get('own') },
            ...(role !== 'Заказчик' ? [{ id: 'customer', kind: 'Заказчик', name: get('customer') }] : []),
            ...(role !== 'Генподрядчик' && get('gc')
              ? [{ id: 'gc', kind: 'Генподрядчик', name: get('gc') }]
              : []),
            ...get('subs')
              .split(';')
              .map((s) => s.trim())
              .filter(Boolean)
              .map((name, i) => ({ id: 'sub' + i, name, kind: 'Субподрядчик' })),
          ]
          const model = {
            project: { name: get('name') },
            blocks: [
              { id: 'site', type: 'object', name: get('site') || get('name'), pinned: true },
              { id: 'rules', type: 'knowledge', name: 'База знаний', pinned: true },
              ...parties.map((p) => ({ ...p, type: 'organization', pinned: p.id === 'own' })),
            ],
            links: parties.map((p) => ({ from: 'site', to: p.id, relation: p.kind })),
          }
          if (await save('@/projects?own=own', model)) {
            go('canvas')
            open({ type: 'bases' })
          }
        }}
      >
        <label>
          Моя роль
          <select value={role} onChange={(e) => setRole(e.target.value)}>
            {state.roles.map((r) => (
              <option key={r}>{r}</option>
            ))}
          </select>
        </label>
        {field('own', 'Моя организация')}
        {field('name', 'Название проекта')}
        {field('site', 'Объект, если название отличается', false)}
        {role !== 'Заказчик' && field('customer', 'Заказчик')}
        {role !== 'Генподрядчик' && field('gc', 'Генподрядчик', false)}
        {field('subs', 'Субподрядчики через точку с запятой', false)}
        <small>
          Для точного сопоставления укажите названия из договора. Создаётся отдельный проект с тремя пустыми
          базами.
        </small>
        <button className="btn primary" disabled={busy}>
          Создать и подключить базы <ArrowRight />
        </button>
      </form>
    </Modal>
  )
}
export function Bases() {
  const { p, state, open, close, busy, save, go } = useApp()
  const [selected, select] = useState('project')
  const files = p.docs.filter((d) => d.scope === selected)
  return (
    <Modal title="Три базы помощника">
      <div className="pad stack bases">
        <div className="base-head">
          <div>
            <small>{state.role}</small>
            <h3>{p.blocks[0].name}</h3>
          </div>
          <button className="btn" onClick={() => open({ type: 'setup' })}>
            <Plus />
            Свой проект
          </button>
        </div>
        <p>
          Помощник использует только подтверждённые документы этого проекта.{' '}
          {state.semantic
            ? 'Векторы E5 сохраняются на сервере проекта.'
            : 'Сейчас доступен только текстовый поиск.'}
        </p>
        {p.sample !== 'terminal' && (
          <button
            className="btn"
            disabled={busy}
            onClick={async () => {
              if (await save('@/terminal', {})) go('canvas')
            }}
          >
            Открыть учебный проект «Терминал»
          </button>
        )}
        <button className="btn" onClick={() => open({ type: 'organization-registry' })}>
          <Building2 size={17} /> Реестр организаций · {state.organizationBindings?.length || 0} привязок
        </button>
        {bases.map(({ key, icon: Icon, name, help }) => {
          const docs = p.docs.filter((d) => d.scope === key)
          const review = docs.filter((d) => d.status === 'review').length
          const block =
            p.blocks.find((b) =>
              key === 'knowledge'
                ? b.type === 'knowledge'
                : key === 'organization'
                  ? b.id === (p.own || 'company')
                  : b.type === 'object',
            )?.id || p.blocks[0].id
          return (
            <section className={'base-card ' + (selected === key ? 'active' : '')} key={key}>
              <button className="base-info" aria-pressed={selected === key} onClick={() => select(key)}>
                <Icon size={19} />
                <div>
                  <b>{name}</b>
                  <small>{help}</small>
                  <small>
                    {docs.length} файлов · {docs.reduce((n, d) => n + (p.vectors?.[d.id] || 0), 0)} векторов
                    {review ? ' · проверить ' + review : ''}
                  </small>
                </div>
              </button>
              <button
                title={'Добавить · ' + name}
                className="icon"
                onClick={() => {
                  select(key)
                  open({ type: 'upload', id: block, scope: key })
                }}
              >
                <Plus />
              </button>
            </section>
          )
        })}
        <h3>{bases.find((b) => b.key === selected)?.name}</h3>
        {!files.length && <p>Нажмите плюс у нужной базы, чтобы добавить файлы или папку.</p>}
        {files.map((d) => (
          <button key={d.id} className="base-file" onClick={() => open({ type: 'document', id: d.id })}>
            {d.status === 'confirmed' ? <CheckCircle2 size={16} /> : <Clock3 size={16} />}
            <div>
              {d.name}
              <small>
                {state.kinds[d.kind]} ·{' '}
                {d.status === 'review'
                  ? 'Открыть и проверить'
                  : d.status === 'rejected'
                    ? 'Исключён'
                    : p.vectors?.[d.id] !== undefined
                      ? 'Векторов · ' + p.vectors[d.id]
                      : 'Вне индекса'}
              </small>
            </div>
          </button>
        ))}
        <small>
          Голос распознаётся на этом же сервере. Аудиозаписи не сохраняются. Для проверки используйте
          обезличенные документы.
        </small>
        <button className="btn primary" onClick={close}>
          К помощнику
        </button>
      </div>
    </Modal>
  )
}
