import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  Check,
  Download,
  FileJson,
  FolderOpen,
  FolderPlus,
  Link2,
  Pencil,
  Pin,
  PinOff,
  Plus,
  Search,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import {
  blockTypes,
  describe,
  download,
  orgs,
  request,
  sharedOutputBlocked,
  useApp,
  type Block,
  type Kind,
  type Layer,
  type Result,
} from './model'
import { DocRow, Empty } from './Pages'
import { Integrations } from './Integrations'
import { Bases, Setup } from './Bases'
import { OrganizationRegistry } from './OrganizationRegistry'
import { FormProfileEditor } from './FormProfileEditor'
import { SharedLibrary, SharedSourceView } from './SharedLibrary'
import { Collaboration } from './Collaboration'
import { Answer } from './Workflow'
import { Review, DraftView, PrintedDraft } from './Review'

export function Modal({
  title,
  children,
  wide = false,
}: {
  title: string
  children: ReactNode
  wide?: boolean
}) {
  const { close } = useApp()
  const dialog = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const last = document.activeElement as HTMLElement
    const first = dialog.current?.querySelector<HTMLElement>('[data-focus]')
    ;(first || dialog.current)?.focus()
    return () => last?.focus()
  }, [])
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={title}
      tabIndex={-1}
      ref={dialog}
      className={'modal ' + (wide ? 'wide' : '')}
      onKeyDown={(e) => {
        if (e.key !== 'Tab') return
        const items = dialog.current!.querySelectorAll<HTMLElement>(
          'button:not(:disabled),input:not([hidden]):not(:disabled),select,textarea',
        )
        const first = items[0],
          last = items[items.length - 1]
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault()
          last.focus()
        }
        if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault()
          first.focus()
        }
      }}
    >
      <div className="modal-head">
        <h2>{title}</h2>
        <button className="icon" onClick={close} title="Закрыть">
          <X />
        </button>
      </div>
      {children}
    </div>
  )
}

function Projects({ create }: { create: boolean }) {
  const { p, state, save, open, go, busy, tell } = useApp()
  const [name, setName] = useState(''),
    [city, setCity] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const switching = useRef(false)
  const submit = async (path: string, data?: unknown) => {
    if (busy || switching.current) return
    switching.current = true
    try {
      if (await save('@' + path, data)) go('canvas')
    } finally { switching.current = false }
  }
  const load = async (f: File) => {
    if (f.size > 500000) return tell('Размер проекта превышает 500 КБ')
    try {
      await submit('/projects', JSON.parse(await f.text()))
    } catch {
      tell('Проверьте формат JSON')
    }
  }
  function exportMap() {
    const [root, ...blocks] = p.blocks
    const spec = { project: { id: root.id, name: root.name, city: root.kind }, blocks, links: p.links }
    download(new Blob([JSON.stringify(spec, null, 2)], { type: 'application/json' }), root.name + '.json')
  }
  if (create)
    return (
      <Modal title="Новый проект">
        <form
          className="pad stack"
          onSubmit={(e) => {
            e.preventDefault()
            submit('/projects', { project: { name, city } })
          }}
        >
          <label>
            Название проекта
            <input
              required
              data-focus
              value={name}
              maxLength={100}
              onChange={(e) => setName(e.target.value)}
              placeholder="Например, ЖК «Рассвет»"
            />
          </label>
          <label>
            Город
            <input
              value={city}
              maxLength={80}
              onChange={(e) => setCity(e.target.value)}
              placeholder="Город строительства"
            />
          </label>
          <button className="btn primary" disabled={busy || !name.trim()}>
            Создать проект
          </button>
        </form>
      </Modal>
    )
  return (
    <Modal title="Мои проекты">
      <div className="pad stack">
        <div className="options">
          {state.projects.map((item, i) => (
            <button
              key={item.id}
              disabled={busy}
              className={item.id === p.id ? 'chosen' : ''}
              onClick={() => submit('/p/' + item.id + '/activate')}
            >
              <img src="/building.svg" />
              {item.name}
              {state.projects.filter((s) => s.name === item.name).length > 1 && (
                <small>№ {state.projects.length - i}</small>
              )}
              {item.id === p.id && <Check />}
            </button>
          ))}
        </div>
        <button className="btn primary" onClick={() => open({ type: 'create' })}>
          <Plus />
          Новый проект
        </button>
        <button className="btn" onClick={() => input.current?.click()}>
          <FileJson />
          Загрузить проект из JSON
        </button>
        <input
          ref={input}
          type="file"
          hidden
          accept=".json"
          onChange={(e) => {
            if (e.target.files?.[0]) load(e.target.files[0])
            e.target.value = ''
          }}
        />
        <button className="btn" onClick={exportMap}>
          <Download />
          Скачать схему без документов
        </button>
        <a className="btn" style={{ textDecoration: 'none' }} href="/bis-web.html" download="BIS-Web.html">
          <Download />
          Скачать BIS Web для просмотра схем
        </a>
        <button className="btn lab-btn" disabled={busy} onClick={() => submit('/lab')}>
          <FolderPlus />
          Хандыга · учебный комплект ПТО
        </button>
        <button className="btn" disabled={busy} onClick={() => submit('/example')}>
          <FolderPlus />
          Создать копию учебного проекта
        </button>
        <p>
          Файл JSON содержит блоки и связи. Документы добавляются отдельно. Все проекты доступны в этом
          браузере.
        </p>
      </div>
    </Modal>
  )
}

function Edit({ b, kind }: { b?: Block; kind?: Kind }) {
  const { p, save, go, close, tell, busy } = useApp()
  const type = b?.type || kind!
  const [name, setName] = useState(
    b?.name || (['knowledge', 'supply', 'pto'].includes(type) ? blockTypes[type][0] : ''),
  )
  const [extra, setExtra] = useState(b?.kind || (type === 'organization' ? 'Заказчик' : ''))
  const [pin, setPin] = useState(b?.pinned || false)
  const [remove, setRemove] = useState(false)
  async function commit() {
    const id = b?.id || crypto.randomUUID()
    const root = p.blocks[0]
    let y = root.y - 120
    const x = root.x + 390
    while (p.blocks.some((n) => Math.abs(n.x - x) < 270 && Math.abs(n.y - y) < 155)) y += 174
    const data = { id, type, kind: extra, name, x: b?.x ?? x, y: b?.y ?? y, pinned: pin }
    if (await save('/blocks', data)) {
      if (!b) go('canvas')
      else close()
      tell(b ? 'Блок обновлён' : 'Блок добавлен')
    }
  }
  return (
    <Modal title={b ? 'Изменить блок' : blockTypes[type][0]}>
      <form
        className="pad stack"
        onSubmit={(e) => {
          e.preventDefault()
          commit()
        }}
      >
        {type === 'organization' && (
          <label>
            Роль организации
            <select value={extra} onChange={(e) => setExtra(e.target.value)}>
              {['', ...Object.keys(orgs)].map((k) => (
                <option key={k} value={k}>
                  {k || 'Другая организация'}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          Название
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Укажите название"
            data-focus
            maxLength={100}
          />
        </label>
        {type === 'project' && (
          <label>
            Город
            <input value={extra} onChange={(e) => setExtra(e.target.value)} maxLength={80} />
          </label>
        )}
        <label className="tick">
          <input type="checkbox" checked={pin} onChange={() => setPin(!pin)} />В быстром доступе
        </label>
        <button disabled={!name.trim() || busy} className="btn primary">
          {b ? 'Сохранить' : 'Добавить на схему'}
        </button>
        {b && type !== 'project' && (
          <button
            className="btn danger"
            type="button"
            onClick={async () => {
              if (!remove) return setRemove(true)
              if (await save('/blocks/' + b.id, undefined, 'DELETE')) go('canvas')
            }}
          >
            <Trash2 />
            {remove ? 'Подтвердить удаление' : 'Удалить блок'}
          </button>
        )}
      </form>
    </Modal>
  )
}
function BlockView({ b }: { b: Block }) {
  const { p, state, open, save } = useApp()
  const binding = state.organizationBindings?.find((item) => item.block === b.id)
  const [title, Icon, color] = describe(b)
  const docs = b.type === 'project' ? p.docs : p.docs.filter((d) => d.blocks.includes(b.id))
  const related = p.links.filter((l) => [l.from, l.to].includes(b.id))
  return (
    <Modal title={b.name}>
      <div className="pad stack">
        <div className="row">
          <span className={'badge ' + color}>
            <Icon />
          </span>
          <b className="grow">{title}</b>
          <button
            className="icon"
            title="Быстрый доступ"
            onClick={() => save('/blocks', { ...b, pinned: !b.pinned })}
          >
            {b.pinned ? <PinOff /> : <Pin />}
          </button>
          <button className="btn" onClick={() => open({ type: 'edit', id: b.id })}>
            <Pencil />
            Изменить
          </button>
        </div>
        {b.type === 'organization' && (
          <button
            className="btn registry-entry"
            onClick={() => open({ type: 'organization-registry', id: b.id })}
          >
            <Link2 /> {binding ? 'Посмотреть привязку к реестру' : 'Привязать к реестру организаций'}
          </button>
        )}
        {related.length > 0 && (
          <div className="tags">
            {related.map((l) => (
              <button
                className="chip"
                key={l.from + '-' + l.to}
                onClick={() => open({ type: 'link', id: String(p.links.indexOf(l)) })}
              >
                <Link2 />
                {p.blocks.find((n) => n.id === (l.from === b.id ? l.to : l.from))?.name}
              </button>
            ))}
          </div>
        )}
        <div className="row">
          <h3>Документы · {docs.length}</h3>
          <button className="btn primary" onClick={() => open({ type: 'upload', id: b.id })}>
            <Upload />
            Загрузить
          </button>
        </div>
        <div className="surface">
          {docs.length ? (
            docs.map((d) => <DocRow key={d.id} d={d} />)
          ) : (
            <Empty text="В блоке пока нет документов" />
          )}
        </div>
      </div>
    </Modal>
  )
}
const MAX_FILE_MIB = 50

function UploadFiles({ id, initialScope }: { id?: string; initialScope?: string }) {
  const [scope, setScope] = useState(initialScope || '')
  const { p, open, close, enqueueUploads, uploads } = useApp()
  const [block, setBlock] = useState(id || '')
  const input = useRef<HTMLInputElement>(null),
    folder = useRef<HTMLInputElement>(null)
  function upload(files: FileList | null) {
    if (files?.length) enqueueUploads(Array.from(files), block, scope)
  }
  return (
    <Modal title="Загрузить документы">
      <div className="pad stack">
        <label>
          База документов
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="">Определить автоматически</option>
            <option value="knowledge">База знаний</option>
            <option value="organization">База организации</option>
            <option value="project">База проекта</option>
          </select>
        </label>
        <label>
          Куда добавить
          <select value={block} onChange={(e) => setBlock(e.target.value)}>
            <option value="">Определить блоки автоматически</option>
            {p.blocks.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        </label>
        <button
          className="dropzone"
          onClick={() => input.current?.click()}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault()
            upload(e.dataTransfer.files)
          }}
        >
          <Upload />
          <b>Выберите файлы или перетащите сюда</b>
          <small>{`PDF, DOC, DOCX, XLSX, CSV, TXT, PNG, JPG · до ${MAX_FILE_MIB} МБ каждый`}</small>
        </button>
        <input
          hidden
          multiple
          ref={input}
          type="file"
          accept=".pdf,.doc,.docx,.xlsx,.csv,.txt,.png,.jpg,.jpeg"
          onChange={(e) => {
            upload(e.target.files)
            e.target.value = ''
          }}
        />
        <input
          hidden
          multiple
          ref={folder}
          type="file"
          {...{ webkitdirectory: '' }}
          onChange={(e) => {
            upload(e.target.files)
            e.target.value = ''
          }}
        />
        <button className="btn" onClick={() => folder.current?.click()}>
          <FolderOpen />
          Загрузить папку
        </button>
        {(
          <button className="source" onClick={() => open({ type: 'projects' })}>
            <FileJson size={16} /> Импорт схемы проекта из JSON
          </button>
        )}
        <p>
          Используйте тестовые данные. Распознавание выполняется на сервере приложения. В черновики попадут
          только подтверждённые значения.
        </p>
        <UploadRows jobs={uploads.filter(j=>j.project===p.id && j.scope===scope && j.block===block)} />
        <div className="row">
          <button className="btn" onClick={() => open({type:'uploads'})}>Очередь загрузки</button>
          <button className="btn primary" onClick={close}>Продолжить работу</button>
        </div>
        <small>Файлы добавляются в фоновую очередь. Можно закрыть окно и загрузить документы в другую базу. Не закрывайте и не обновляйте вкладку до окончания обработки.</small>
      </div>
    </Modal>
  )
}
function UploadRows({jobs}: {jobs: ReturnType<typeof useApp>['uploads']}) {
  const {reviewUpload,busy,p} = useApp()
  const scopes: Record<string,string> = {knowledge:'База знаний',organization:'База организации',project:'База проекта','':'Автоматически'}
  const label = {queued:'Ожидает',processing:'Обрабатывается',done:'Загружен',failed:'Ошибка'}
  return <>{jobs.map(job => <div className="notice" key={job.id} data-testid="upload-job">
        <b>{job.name}</b>
        <div>{job.projectName} · {scopes[job.scope] || job.scope} · {job.blockName}</div>
        <div>{job.duplicate ? 'Уже загружен' : label[job.status]}{job.status==='processing' && job.total ? ' · страницы '+job.processed+' из '+job.total : ''}{job.error ? ' · '+job.error : ''}</div>
        {job.doc && <button className="btn" disabled={busy} onClick={()=>void reviewUpload(job)}>{job.project===p.id ? 'Открыть и проверить' : 'Перейти к проекту и проверить'}</button>}
      </div>)}</>
}
function UploadQueue() {
  const {uploads, clearFinishedUploads} = useApp()
  return <Modal title="Очередь загрузки">
    <div className="pad stack">
      <p>Обработка продолжается при переходе между разделами. Одновременно обрабатываются не более двух файлов. При закрытии или обновлении вкладки очередь может прерваться.</p>
      {uploads.length===0 && <p>Пока нет файлов в очереди.</p>}
      <UploadRows jobs={uploads} />
      {uploads.some(j=>j.status==='done'||j.status==='failed') && <button className="btn" onClick={clearFinishedUploads}>Очистить завершённые</button>}
    </div>
  </Modal>
}

function SearchPanel({ query }: { query: string }) {
  const { p, base, open, tell, state } = useApp()
  const [q, setQ] = useState(query)
  const [loading, setLoading] = useState(false)
  const [results, setResults] = useState<Result[]>([])
  const s = q.trim().toLowerCase()
  useEffect(() => {
    let valid = true
    setResults([])
    setLoading(s.length >= 3)
    const timer = setTimeout(async () => {
      if (s.length < 3) return
      try {
        const found = await request(base + '/search?q=' + encodeURIComponent(s))
        if (valid) setResults(found)
      } catch (e) {
        tell((e as Error).message)
      } finally {
        if (valid) setLoading(false)
      }
    }, 250)
    return () => {
      valid = false
      clearTimeout(timer)
    }
  }, [s])
  const blocks = p.blocks.filter((b) => (b.name + ' ' + describe(b)[0]).toLowerCase().includes(s))
  const docs = p.docs.filter((d) => d.name.toLowerCase().includes(s))
  return (
    <Modal title="Поиск по проекту">
      <div className="pad stack">
        <label className="filter">
          <Search />
          <input
            data-focus
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Блок, документ или вопрос по проекту"
          />
        </label>
        {loading && <p>Ищу в загруженных источниках…</p>}
        {results.length > 0 && (
          <>
            <h3>{state.semantic ? 'Смысловой поиск' : 'Поиск по тексту'} · источники</h3>
            {results.map((r, i) => (
              <button
                key={i}
                className="result"
                onClick={() => open({ type: 'document', id: r.doc, ref: r.ref })}
              >
                {r.text}
                <small>
                  {r.name} · {r.ref}{r.provisional ? ' · Автоматически прочитано, не проверено' : ''}
                  {r.provisional && r.warning && <span> · {r.warning}</span>}
                </small>
              </button>
            ))}
          </>
        )}
        {!loading && !docs.length && !blocks.length && !results.length && (
          <Empty text="Совпадений пока нет" />
        )}
        {blocks.length > 0 && (
          <div className="options">
            {blocks.map((b) => {
              const [, Icon, color] = describe(b)
              return (
                <button key={b.id} onClick={() => open({ type: 'block', id: b.id })}>
                  <Icon className={color} />
                  {b.name}
                </button>
              )
            })}
          </div>
        )}
        {docs.length > 0 && (
          <div className="surface">
            {docs.map((d) => (
              <DocRow key={d.id} d={d} />
            ))}
          </div>
        )}
      </div>
    </Modal>
  )
}
function LinkEdit({ index }: { index: number }) {
  const { p, save, close } = useApp()
  const link = p.links[index]
  const [relation, set] = useState(link?.relation || '')
  if (!link) return null
  const commit = async (remove: boolean) => {
    const next = [...p.links]
    if (remove) next.splice(index, 1)
    else next[index] = { ...link, relation }
    if (await save('/links', next)) close()
  }
  return (
    <Modal title="Связь блоков">
      <div className="pad stack">
        <b>
          {p.blocks.find((b) => b.id === link.from)?.name} — {p.blocks.find((b) => b.id === link.to)?.name}
        </b>
        <label>
          Назначение связи
          <input data-focus maxLength={60} value={relation} onChange={(e) => set(e.target.value)} />
        </label>
        <button className="btn primary" onClick={() => commit(false)}>
          Сохранить
        </button>
        <button className="btn danger" onClick={() => commit(true)}>
          Убрать связь
        </button>
      </div>
    </Modal>
  )
}

export function Panels({ layer: l }: { layer: Layer }) {
  const { state, p, open, close, save } = useApp()
  const b = p.blocks.find((b) => b.id === l.id)
  switch (l.type) {
    case 'bases':
      return <Bases />
    case 'organization-registry':
      return <OrganizationRegistry key={p.id} initialBlock={l.id} />
    case 'form-profile':
      return <FormProfileEditor key={p.id + ':' + l.id} id={l.id!} />
    case 'collaboration':
      return <Collaboration key={p.id} />
    case 'shared-library':
      return <SharedLibrary key={p.id} />
    case 'setup':
      return <Setup />
    case 'integrations':
      return <Integrations initial={l.query || ''} />
    case 'projects':
    case 'create':
      return <Projects create={l.type === 'create'} />
    case 'roles':
      return (
        <Modal title="Выберите роль">
          <div className="pad stack">
            <p>
              В учебном проекте роли используются для отметки проверяющего. Все роли работают с данными вашей
              сессии.
            </p>
            {p.own && (
              <p>
                Роль текущего проекта определяется вашей организацией. Для другой роли откройте «Три базы» и
                выберите «Свой проект».
              </p>
            )}
            <div className="options">
              {state.roles.map((k) => (
                <button
                  disabled={!!p.own}
                  className={state.role === k ? 'chosen' : ''}
                  key={k}
                  onClick={async () => {
                    if (await save('@/role/' + encodeURIComponent(k))) close()
                  }}
                >
                  {k}
                  {state.role === k && <Check />}
                </button>
              ))}
            </div>
          </div>
        </Modal>
      )
    case 'add':
      return (
        <Modal title="Добавить блок">
          <div className="pad stack">
            <div className="grid">
              {(Object.keys(blockTypes) as Kind[]).map((k) => {
                const [label, Icon, color] = blockTypes[k]
                return (
                  <button
                    key={k}
                    onClick={() => open(k === 'project' ? { type: 'create' } : { type: 'edit', kind: k })}
                  >
                    <span className={'badge ' + color}>
                      <Icon />
                    </span>
                    {label}
                  </button>
                )
              })}
            </div>
            <p>
              Новый блок свяжется с проектом автоматически. Выбор «Проект» создаст отдельное рабочее
              пространство.
            </p>
          </div>
        </Modal>
      )
    case 'block':
      return b ? <BlockView b={b} /> : null
    case 'edit':
      return <Edit b={b} kind={l.kind} />
    case 'document':
      return p.docs.some((doc) => doc.id === l.id) ? (
        <Review id={l.id!} focus={l.ref} field={l.field} />
      ) : (
        <SharedSourceView key={p.id + ':' + l.id} id={l.id!} focus={l.ref} />
      )
    case 'answer':
      return <Answer query={l.query || ''} result={l.outcome!} />
    case 'sheets':
      return sharedOutputBlocked(state) ? (
        <Modal title="Предпросмотр">
          <div className="pad notice issue">Выдача черновика заблокирована.</div>
        </Modal>
      ) : (
        <PrintedDraft id={l.id!} />
      )
    case 'draft':
      return <DraftView id={l.id!} />
    case 'link':
      return <LinkEdit index={Number(l.id)} />
    case 'uploads':
      return <UploadQueue />
    case 'upload':
      return <UploadFiles id={l.id} initialScope={l.scope} />
    case 'search':
      return <SearchPanel query={l.query || ''} />
    case 'help':
      return (
        <Modal title="Как работать в СтройСводе">
          <div className="pad stack guide">
            <h3>Начните со схемы</h3>
            <p>
              Перемещайте блоки мышью. Прокрутка меняет масштаб, зажатое колёсико двигает холст. Протяните
              линию между точками двух блоков, чтобы связать их. Нажмите на связь для редактирования.
            </p>
            <h3>Проверьте учебный проект</h3>
            <p>
              Откройте уведомление по объекту в разделе «Документы» и при необходимости подтвердите данные. Затем выберите «Составить письмо».
              Реквизиты и основание подтянутся автоматически.
            </p>
            <h3>Загрузите свои тестовые данные</h3>
            <p>
              Нажмите на название проекта, создайте новый или импортируйте JSON. Для извлечения реквизитов
              используйте строки вида «Заказчик: ТОО Пример». В бланках обозначайте поля двойными фигурными
              скобками, например {'{{Заказчик}}'}. Примеры доступны в базе знаний.
            </p>
            <h3>Автоматические действия</h3>
            <p>
              Доступны письмо о приостановлении, акт монтажа опоры, спецификация из таблиц и поиск фрагментов
              по вопросу. Подключить свою модель или обмениваться заданиями с агентами можно в разделе «ИИ и
              MCP». Для вопросов с документами сначала просмотрите выдержки и подтвердите отправку. Проверяйте
              черновики до подписания.
            </p>
            <p>
              Тестовые проекты привязаны к хранилищу этого браузера. После очистки данных сайта доступ к ним
              будет потерян.
            </p>
          </div>
        </Modal>
      )
  }
}
