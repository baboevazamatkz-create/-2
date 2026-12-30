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
import { Setup } from './Bases'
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
  const { p, state, save, open, close, go, busy, tell } = useApp()
  const [name, setName] = useState(''),
    [city, setCity] = useState(''),
    [own, setOwn] = useState(''),
    [ownRole, setOwnRole] = useState(state.role)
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
            submit(own.trim() ? '/projects?own=own' : '/projects', { project: { name, city }, ...(own.trim() ? { blocks: [{id:'own', type:'organization', kind:ownRole, name:own.trim(), pinned:true}] } : {}) })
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
          <label>
            Моя организация (необязательно)
            <input value={own} maxLength={100} onChange={(e) => setOwn(e.target.value)} />
          </label>
          {own.trim() && <label>
            Моя роль
            <select value={ownRole} onChange={(e) => setOwnRole(e.target.value)}>
              {state.roles.map(r => <option key={r}>{r}</option>)}
            </select>
          </label>}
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
        <button className="btn" onClick={()=>{close();open({type:'setup'})}}><Plus/>Новый проект с участниками</button>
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
        <button className="btn" disabled={busy} onClick={()=>submit('/terminal')}><FolderPlus/>Открыть учебный проект «Терминал»</button>
        <button className="btn" onClick={()=>{close();open({type:'organization-registry'})}}>Реестр организаций · {state.organizationBindings?.length||0}</button>
        <button className="btn" onClick={()=>{close();open({type:'shared-library'})}}>Общая библиотека · {state.sharedSources?.length||0}</button>
      </div>
    </Modal>
  )
}

function Edit({ b, kind, organizationRole }: { b?: Block; kind?: Kind; organizationRole?: string }) {
  const { p, save, go, close, tell, busy } = useApp()
  const type = b?.type || kind!
  const [name, setName] = useState(
    b?.name || (['knowledge', 'supply', 'pto'].includes(type) ? blockTypes[type][0] : ''),
  )
  const [extra, setExtra] = useState(b?.kind || (type === 'organization' ? organizationRole || 'Заказчик' : ''))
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
    <Modal title={b ? 'Изменить блок' : organizationRole || blockTypes[type][0]}>
      <form
        className="pad stack"
        onSubmit={(e) => {
          e.preventDefault()
          commit()
        }}
      >
        {type === 'organization' && (b || !organizationRole) && (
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
const registerDigits: Readonly<Record<string, number>> = {
  'ИНН': 12,
  'КПП': 9,
  'ОГРН': 15,
  'БИК': 9,
  'Расчётный счёт': 20,
  'Корреспондентский счёт': 20,
}

function RegisterValueInput({label,value,onChange}:{label:string;value:string;onChange:(value:string)=>void}) {
  const limit=registerDigits[label]
  const digits=(text:string)=>text.replace(/[^0-9]/g,'')
  return <input aria-label={label} type="text" value={value}
    maxLength={limit??(label==='Наименование'?100:500)} inputMode={limit?'numeric':undefined}
    required={label==='Наименование'}
    onChange={e=>onChange(limit?digits(e.target.value).slice(0,limit):e.target.value)}
    onPaste={limit?e=>{
      e.preventDefault()
      const input=e.currentTarget
      const start=input.selectionStart??value.length,end=input.selectionEnd??start
      const insert=digits(e.clipboardData.getData('text')).slice(0,Math.max(0,limit-value.length+end-start))
      const next=value.slice(0,start)+insert+value.slice(end)
      onChange(next)
      requestAnimationFrame(()=>{if(input.isConnected&&document.activeElement===input)input.setSelectionRange(start+insert.length,start+insert.length)})
    }:undefined}/>
}

function BlockView({ b }: { b: Block }) {
  const { p, state, open, save, base, tell, busy } = useApp()
  const binding = state.organizationBindings?.find((item) => item.block === b.id)
  const [title, Icon, color] = describe(b)

  type Register = { values: Record<string,string>; suggestions: Record<string,{source:string}>; revision:string; confirmed: boolean; archive: {id:string;title:string;sha:string}[] }
  const [register,setRegister] = useState<Register|null>(null)
  useEffect(()=>{
    let valid=true
    request(base+'/blocks/'+b.id+'/register').then(r=>{if(valid)setRegister(r)}).catch(e=>{if(valid)tell(String(e))})
    return ()=>{valid=false}
  },[base,b.id])
  const types = b.type==='pto' ? ['act','aosr'] : b.type==='supply' ? ['offer'] : []
  const archived = register?.archive || []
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
        {register && <form className="stack" onSubmit={async e=>{
          e.preventDefault()
          if(await save('/blocks/'+b.id+'/register',{values:register.values,expectedRevision:register.revision})){
            tell('Данные блока подтверждены')
            setRegister(await request(base+'/blocks/'+b.id+'/register'))
          }
        }}>
          <div className="row"><h3 className="grow">{b.type==='organization'?'Реквизиты организации':'Данные блока'}</h3>{register.confirmed&&<small>Подтверждено</small>}</div>
          {Object.entries(register.values).map(([label,value])=><label key={label}>
            {label}
            <RegisterValueInput label={label} value={value}
              onChange={next=>setRegister({...register,confirmed:false,values:{...register.values,[label]:next}})}/>
            {register.suggestions[label]&&<small>{register.suggestions[label].source}</small>}
          </label>)}
          <button className="btn primary" disabled={busy}><Check/>Подтвердить данные</button>
        </form>}
        {types.length>0&&<><h3>Архив сформированных документов</h3>
          {archived.length===0?<Empty text="Нет сформированных документов"/>:archived.map(d=><button key={d.id} className="btn" onClick={async()=>{
              try { download(await request(base+'/orders/'+d.id+'/word?sha='+encodeURIComponent(d.sha),'GET',undefined,true), d.title+'.docx') } catch(e){tell(String(e))}
            }}><Download/>{d.title}</button>)}
        </>}
      </div>
    </Modal>
  )
}
const MAX_FILE_MIB = 50

function UploadFiles({ id, initialScope }: { id?: string; initialScope?: string }) {
  const { close, enqueueUploads, tell } = useApp()
  const [files,setFiles] = useState<File[]>([])
  const input = useRef<HTMLInputElement>(null), folder = useRef<HTMLInputElement>(null)
  function stage(items:FileList|null) {
    if(!items?.length)return
    const incoming=Array.from(items)
    if(files.length+incoming.length>100){tell('За один раз можно выбрать не больше 100 файлов.');return}
    setFiles(old=>[...old,...incoming])
  }
  return <Modal title="Загрузить документы">
    <div className="pad stack upload-compact" data-testid="upload-selection" data-scope={initialScope||''}>
      <button className="dropzone" onClick={()=>input.current?.click()} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();stage(e.dataTransfer.files)}}>
        <Upload/><b>Выберите файлы или перетащите</b>
        <small>{'PDF, DOC, DOCX, XLSX, CSV, TXT, PNG, JPG · до '+MAX_FILE_MIB+' МБ'}</small>
      </button>
      <input hidden multiple ref={input} type="file" accept=".pdf,.doc,.docx,.xlsx,.csv,.txt,.png,.jpg,.jpeg" onChange={e=>{stage(e.target.files);e.target.value=''}}/>
      <input hidden multiple ref={folder} type="file" {...{webkitdirectory:''}} onChange={e=>{stage(e.target.files);e.target.value=''}}/>
      <button className="btn" onClick={()=>folder.current?.click()}><FolderOpen/>Загрузить папку</button>
      {!!files.length&&<div className="selected-upload-files">
        {files.map((f,i)=><div className="selected-upload-file" key={i+':'+f.name}><span>{f.name}</span><small>{Math.max(1,Math.round(f.size/1024))} КБ</small><button className="icon" aria-label={'Убрать '+f.name} onClick={()=>setFiles(old=>old.filter((_,j)=>j!==i))}><X size={15}/></button></div>)}
      </div>}
      <button className="btn primary" disabled={!files.length} onClick={()=>{if(enqueueUploads(files,id||'',initialScope||''))close()}}><Upload size={17}/>Загрузить{files.length?' ('+files.length+')':''}</button>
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
                Роль текущего проекта определяется вашей организацией.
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
              {(['Заказчик','Подрядчик','Генподрядчик','Субподрядчик','Застройщик','Инвестор','Проектировщик','Технический заказчик','Поставщик','Технадзор']).map(role=>{
                const [label,Icon,color]=orgs[role]
                return <button key={role} onClick={()=>open({type:'edit',kind:'organization',organizationRole:role})}>
                  <span className={'badge '+color}><Icon/></span>{label}
                </button>
              })}
              {(Object.keys(blockTypes) as Kind[]).filter(k=>k!=='project'&&k!=='organization').map(k=>{
                const [label,Icon,color]=blockTypes[k]
                return <button key={k} onClick={()=>open({type:'edit',kind:k})}><span className={'badge '+color}><Icon/></span>{label}</button>
              })}
            </div>
          </div>
        </Modal>
      )
    case 'block':
      return b ? <BlockView b={b} /> : null
    case 'edit':
      return <Edit b={b} kind={l.kind} organizationRole={l.organizationRole} />
    case 'document':
      return p.docs.some((doc) => doc.id === l.id) ? (
        <Review id={l.id!} focus={l.ref} field={l.field} editDocument={l.editDocument} />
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
    case 'upload':
      return <UploadFiles id={l.id} initialScope={l.scope} />
    case 'search':
      return <SearchPanel query={l.query || ''} />
  }
}
