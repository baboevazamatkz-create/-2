import { useEffect, useState, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Database,
  ChevronsUpDown,
  CircleHelp,
  CloudCheck,
  Plug,
  LoaderCircle,
  PanelLeft,
  Plus,
  Search,
  Upload,
  UserRound,
  X,
} from 'lucide-react'
import {
  acceptance,
  accountMode,
  accountSession,
  sessionKey,
  clearAccountSession,
  loginAccount,
  AppContext,
  labMode,
  hasSharedSources,
  describe,
  download,
  nav,
  request,
  start,
  useApp,
  type State,
  type Page,
  type Layer,
  type ChatTurn,
  type Context,
  type UploadJob,
} from './model'
import { Canvas, Composer } from './Graph'
import { Panels } from './Panels'
import { Documents, Orders, Specification } from './Pages'
import '@fontsource-variable/inter'
import '@xyflow/react/dist/style.css'
import './style.css'
import './workflow.css'

function Sidebar() {
  const { p, page, state, go, open } = useApp()
  const pinned = p.blocks.filter((b) => b.pinned)
  return (
    <aside>
      <div className="brand">
        <img src="/logo.svg" />
        {acceptance ? 'BIS · Приёмка' : labMode ? 'BIS · Стенд' : 'СтройСвод'}
      </div>
      <button className="switch" onClick={() => open({ type: 'projects' })}>
        <img alt="" src="/building.svg" />
        <span>
          <b>{p.blocks[0].name}</b>
          <small>{p.blocks[0].kind || 'Текущий проект'}</small>
        </span>
        <ChevronsUpDown size={16} />
      </button>
      <nav>
        <div className="label">Рабочая область</div>
        {(Object.keys(nav) as Page[]).map((key) => {
          const [title, Icon] = nav[key]
          const n =
            key === 'docs'
              ? p.docs.length
              : key === 'orders' ? p.drafts.length : 0
          return (
            <button key={key} className={page === key ? 'active' : ''} onClick={() => go(key)}>
              <Icon />
              {title}
              {n > 0 && <span className="counter">{n}</span>}
            </button>
          )
        })}
        {pinned.length > 0 && (
          <>
            <div className="label">Быстрый доступ</div>
            {pinned.map((b) => {
              const [, Icon, color] = describe(b)
              return (
                <button key={b.id} onClick={() => open({ type: 'block', id: b.id })}>
                  <Icon className={color} />
                  <span>{b.name}</span>
                </button>
              )
            })}
          </>
        )}
      </nav>
      {!acceptance && !accountMode && (
        <button className="help connect-entry" onClick={() => open({ type: 'integrations' })}>
          <Plug />
          ИИ и MCP {state.connected && <i aria-label="Есть подключения" />}
        </button>
      )}
      {accountMode && <button className="help" onClick={() => open({ type: 'collaboration' })}>Совместная работа</button>}
      {accountMode && <button className="help" onClick={async () => {
        let message = 'Вы вышли из аккаунта.'
        try { await request('/auth/logout', 'POST') }
        catch { message = 'Локальная сессия удалена. Отзыв на сервере не подтверждён.' }
        clearAccountSession()
        showLogin(message)
      }}>Выйти из аккаунта</button>}
      <button className="help" onClick={() => open({ type: 'help' })}>
        <CircleHelp />
        Помощь
      </button>
      <div className="profile">
        <button onClick={() => open({ type: 'roles' })}>
          <div className="avatar">
            <UserRound size={20} />
          </div>
          <span>
            <b>{state.role}</b>
            <small>{accountMode ? 'Роль в проекте' : 'Тестовая роль'}</small>
          </span>
          <ChevronsUpDown size={16} />
        </button>
      </div>
    </aside>
  )
}
function App({ initial }: { initial: State }) {
  const [state, setState] = useState(initial)
  const [page, setPage] = useState<Page>('canvas')
  const [layers, setLayers] = useState<Layer[]>([])
  const [toast, setToast] = useState('')
  const [busy, setBusy] = useState(0)
  const chatKey = 'bis.chat.v1'
  const [chats, setChats] = useState<Record<string, ChatTurn[]>>(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(chatKey) || '{}')
      return saved && typeof saved === 'object' && !Array.isArray(saved)
        ? Object.fromEntries(Object.entries(saved).filter(([,turns]) => Array.isArray(turns)) ) as Record<string, ChatTurn[]> : {}
    } catch { return {} }
  })
  const chatRunning = useRef(false)
  const [chatBusy,setChatBusy] = useState(false)
  const privateChatProjects = useRef(new Set<string>())
  useEffect(() => {
    if (hasSharedSources(state)) privateChatProjects.current.add(state.project.id)
    // History is local to this tab, bounded, and not persisted for shared-source projects.
    try {
      sessionStorage.setItem(chatKey, JSON.stringify(Object.fromEntries(Object.entries(chats)
        .filter(([project]) => !privateChatProjects.current.has(project))
        .slice(-12).map(([project, turns]) => [project, turns.slice(-30).map(t => t.pending
          ? {...t, pending:false, error:'Ответ не получен. Проверьте список поручений перед повторной отправкой.'} : t)]))))
    } catch { /* A full/disabled browser store does not prevent in-memory chat. */ }
  }, [chats, state])
  const [toggle, setToggle] = useState(false)
  const [uploads, setUploads] = useState<UploadJob[]>([])
  const live = useRef(true)
  const uploadId = useRef(0)
  const runningUploads = useRef(0)
  type PendingUpload = { job: UploadJob; file: File }
  const uploadQueue = useRef<PendingUpload[]>([])
  const activeState = useRef(state)
  activeState.current = state
  const queueSession = useRef(sessionKey())
  useEffect(() => {
    live.current = true
    const warn = (event: BeforeUnloadEvent) => {
      if (runningUploads.current || uploadQueue.current.length) {
        event.preventDefault()
        event.returnValue = ''
      }
    }
    window.addEventListener('beforeunload', warn)
    return () => {
      live.current = false
      uploadQueue.current = []
      window.removeEventListener('beforeunload', warn)
    }
  }, [])
  const timer = useRef<number>(0)
  const p = state.project,
    base = '/p/' + p.id
  const tell = (s: string) => {
    setToast(s)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setToast(''), 4000)
  }
  // An inactive project's upload may finish just as its activation response
  // is in flight. Re-read on activation so that response cannot hide new files.
  const refreshedProject = useRef(p.id)
  useEffect(() => {
    if (refreshedProject.current === p.id) return
    refreshedProject.current = p.id
    let current = true
    request('/workspace').then((next: State) => {
      if (current) setState(prev => prev.project.id === p.id && next.project.id === p.id
        && next.project.version > prev.project.version ? {...prev, project:next.project} : prev)
    }).catch(() => { /* The activation response is still usable. */ })
    return () => { current = false }
  }, [p.id])
  const manifest = p.docs
    .filter((d) => d.status === 'confirmed')
    .map((d) => d.revision)
    .join(',')
  const hasShared = hasSharedSources(state)
  useEffect(() => {
    if (!state.semantic || !manifest || hasShared) return
    let current = true
    request(base + '/index', 'POST')
      .then((vectors) => {
        if (current)
          setState((prev) =>
            prev.project.id !== p.id ? prev : { ...prev, project: { ...prev.project, vectors } },
          )
      })
      .catch(() => {
        if (current) tell('Векторный индекс недоступен. Работает поиск по тексту.')
      })
    return () => {
      current = false
    }
  }, [base, manifest, state.semantic, hasShared])
  const go = (v: Page) => {
    setPage(v)
    setLayers([])
    if (innerWidth < 1060) setToggle(false)
  }
  const open = (layer: Layer) => {
    setLayers((old) => [...old, layer])
    if (innerWidth < 1060) setToggle(false)
  }
  const close = () => setLayers((old) => old.slice(0, -1))
  const save: Context['save'] = async (path, data, method = 'POST', onError, background = false) => {
    const issuedSession = sessionKey()
    if (!background) setBusy((n) => n + 1)
    try {
      const next: State = await request(path.startsWith('@') ? path.slice(1) : base + path, method, data)
      if (!live.current || sessionKey() !== issuedSession) return
      setState((prev) =>
        prev.project.id === next.project.id && prev.project.version > next.project.version
          ? prev
          : prev.project.id !== p.id && next.project.id === p.id
            ? prev
            : next,
      )
      return next
    } catch (err) {
      if (!live.current || sessionKey() !== issuedSession) return
      const message = err instanceof Error ? err.message : 'Не удалось выполнить запрос'
      tell(message)
      onError?.(message)
    } finally {
      if (!background) setBusy((n) => n - 1)
    }
  }
  const markUpload = (id: number, changes: Partial<UploadJob>) => {
    if (live.current) setUploads(old => old.map(job => job.id === id ? { ...job, ...changes, ...(changes.processed !== undefined ? {processed: Math.max(job.processed || 0, changes.processed)} : {}) } : job))
  }
  // Queue entries belong to their captured project/base, not the currently visible modal.
  // Uploads use the server's existing independent transaction, never the global save spinner.
  const pumpUploads = () => {
    while (live.current && sessionKey() === queueSession.current && runningUploads.current < 2 && uploadQueue.current.length) {
      const {job, file} = uploadQueue.current.shift()!
      runningUploads.current += 1
      markUpload(job.id, {status: 'processing'})
      const data = new FormData()
      data.set('file', file)
      const serverJob = crypto.randomUUID()
      const progressPath = '/p/' + encodeURIComponent(job.project) + '/uploads/' + serverJob + '/progress'
      const timer = window.setInterval(() => {
        if (live.current && sessionKey() === queueSession.current) void request(progressPath).then(v => {
          if (v.total) markUpload(job.id, {processed:v.processed,total:v.total})
        }).catch(() => {})
      }, 2500)
      void request('/p/' + encodeURIComponent(job.project) + '/upload?block=' + encodeURIComponent(job.block) + '&scope=' + encodeURIComponent(job.scope) + '&job=' + serverJob, 'POST', data)
        .then((next: State) => {
          if (!live.current || sessionKey() !== queueSession.current) return
          if (!next.uploaded) throw new Error('Сервер не вернул загруженный документ')
          // Project version is monotonically increased by the upload transaction.
          // Do not switch project or overwrite newer edits, project-list/role state.
          setState(prev => prev.project.id !== job.project || next.project.id !== job.project ||
            prev.project.version > next.project.version ? prev : {
              ...prev,
              project: next.project,
              organizationBindings: next.organizationBindings,
              sharedSources: next.sharedSources,
              sharedReadOnly: next.sharedReadOnly,
              sharedArtifacts: next.sharedArtifacts,
              sharedIndex: next.sharedIndex,
            })
          markUpload(job.id, {status:'done',doc:next.uploaded,duplicate:next.duplicate})

        })
        .catch(err => markUpload(job.id,{status:'failed',error:err instanceof Error ? err.message : 'Ошибка обработки'}))
        .finally(() => { window.clearInterval(timer); runningUploads.current -= 1; pumpUploads() })
    }
  }
  const enqueueUploads: Context['enqueueUploads'] = (files, block, scope) => {
    if (files.length > 100 || files.length + runningUploads.current + uploadQueue.current.length > 100)
      return tell('В очереди может быть не больше 100 файлов.')
    const project = activeState.current.project
    const entries = files.map(file => {
      const job: UploadJob = {id:++uploadId.current,name:file.name,project:project.id,
        projectName:project.blocks[0].name,block,blockName:project.blocks.find(b=>b.id===block)?.name || 'Автоматически',
        scope,status:file.size > 50*1024*1024 ? 'failed' : 'queued',
        ...(file.size > 50*1024*1024 ? {error:'Больше 50 МБ'} : {})}
      if (job.status === 'queued') uploadQueue.current.push({job,file})
      return job
    })
    setUploads(old => [...old.filter(j=>j.status==='queued'||j.status==='processing'),...old.filter(j=>j.status==='done'||j.status==='failed').slice(-100), ...entries])
    pumpUploads()
  }
  const reviewUpload: Context['reviewUpload'] = async job => {
    if (job.status !== 'done' || !job.doc) return
    if (activeState.current.project.id !== job.project) {
      if (!await save('@/p/'+encodeURIComponent(job.project)+'/activate',undefined)) return
      go('canvas')
      open({type:'document',id:job.doc})
      return
    }
    setLayers(old => [...old.slice(0,-1), {type:'document',id:job.doc}])
  }
  const clearFinishedUploads = () => setUploads(old=>old.filter(j=>j.status==='queued'||j.status==='processing'))
  const file = async (path: string, name: string) => {
    try {
      download(await request(base + path, 'GET', undefined, true), name)
      return true
    } catch (err) {
      tell((err as Error).message)
      return false
    }
  }
  const command: Context['command'] = async (query, task, proposal, formChoice, stayInDraft = false) => {
    if (busy || chatRunning.current || !query.trim()) return
    chatRunning.current = true
    setChatBusy(true)
    const project = p.id
    const id = crypto.randomUUID()
    const issuedSession = sessionKey()
    const append = (changes: Partial<ChatTurn>) => {
      if (!live.current || sessionKey() !== issuedSession) return
      setChats(old => {
        const turns = old[project] || []
        return {...old, [project]: (turns.some(t => t.id === id)
          ? turns.map(t => t.id === id ? {...t, ...changes} : t)
          : [...turns, {id,query,...changes}]).slice(-30)}
      })
    }
    if (hasSharedSources(state)) privateChatProjects.current.add(project)
    append({pending:true})
    if (!stayInDraft) setLayers([])
    try {
    let failure = 'Не удалось выполнить поручение. Повторите попытку.'
    const previous = chats[project]?.at(-1)?.result?.context
    const next = await save('/command', { query, task, proposal, formChoice, context: previous || undefined, automatic: true, version: p.version }, 'POST', (message) => {failure=message}, true)
    const result = next?.result
    if (!next || !result) {
      append({pending:false,error:failure})
      return
    }
    append({pending:false,result})
    const draft = next.project.drafts.find(d => d.id === result.draft)
    if ((result.kind === 'download' || result.kind === 'package') && draft?.artifact.sha256) {
      if (!live.current || activeState.current.project.id !== project || sessionKey() !== issuedSession) {
        append({notice:'Скачивание не начато: открыт другой проект. Откройте черновик после возврата к проекту.'})
      } else {
        const word = result.kind === 'download'
        const ok = await file('/orders/' + draft.id + (word ? '/word' : '/package'),
          (word ? 'Черновик · ' : 'ПТО · ') + draft.title + (word ? '.docx' : '.zip'))
        append({notice:ok ? 'Файл передан браузеру для скачивания.' : 'Не удалось скачать файл. Откройте текущую редакцию черновика и повторите попытку.'})
      }
    }
    } finally { chatRunning.current = false; if (live.current) setChatBusy(false) }
  }
  useEffect(() => {
    function keys(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        close()
        if (innerWidth < 1060) setToggle(false)
      }
      if (e.key.toLowerCase() === 'k' && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        open({ type: 'search' })
      }
    }
    window.addEventListener('keydown', keys)
    return () => window.removeEventListener('keydown', keys)
  }, [])
  const connected = (v: boolean) =>
    setState((prev) => (prev.project.id === p.id ? { ...prev, connected: v } : prev))
  const value = { chat: chats[p.id] || [], chatBusy, connected, state, p, base, page, go, open, close, tell, save, file, command, busy: !!busy, uploads, enqueueUploads, reviewUpload, clearFinishedUploads }
  return (
    <AppContext.Provider value={value}>
      <div className={'app ' + (toggle ? 'toggled' : '')}>
        <div className="shade" onClick={() => setToggle(false)} />
        <Sidebar />
        <main>
          <header>
            <button className="icon menu" title="Меню" onClick={() => setToggle(!toggle)}>
              <PanelLeft size={20} />
            </button>
            <i />
            <h1>{nav[page][0]}</h1>
            <span className="saved" title={busy ? 'Сохранение...' : 'Изменения сохранены'}>
              {busy ? <LoaderCircle className="spin" /> : <CloudCheck />}
            </span>
            <div className="actions">
              <button className="btn base-launch" title="Три базы" onClick={() => open({ type: 'bases' })}>
                <Database size={17} />
                <span>Три базы</span>
              </button>
              <button className="search" onClick={() => open({ type: 'search' })} aria-label="Поиск">
                <Search />
                <span>Поиск</span>
                <kbd>{navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'} K</kbd>
              </button>
              <button className="btn" title="Очередь загрузки" aria-label="Очередь загрузки" onClick={() => open({ type: 'uploads' })}>
                <Upload size={16} />
                <span>Очередь {uploads.filter(j=>j.status==='processing'||j.status==='queued').length || ''}</span>
              </button>
              <button className="btn" onClick={() => open({ type: 'upload' })} title="Загрузить">
                <Upload />
                <span>Загрузить</span>
              </button>
              <button className="btn primary" onClick={() => open({ type: 'add' })} title="Добавить блок">
                <Plus />
                <span>Добавить блок</span>
              </button>
            </div>
          </header>
          {page === 'canvas' ? (
            <Canvas key={p.id} />
          ) : page === 'orders' ? (
            <Orders />
          ) : page === 'spec' ? (
            <Specification />
          ) : (
            <Documents key={page} />
          )}
          {page !== 'canvas' && page !== 'orders' && <div className="workspace-chat"><Composer key={p.id}/></div>}
        </main>
      </div>
      {layers.map((l, i) => (
        <div
          key={i}
          className="backdrop"
          hidden={i !== layers.length - 1}
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) close()
          }}
        >
          <Panels key={p.id + l.type + (l.id || '')} layer={l} />
        </div>
      ))}
      {toast && (
        <div className="toast" role="status">
          {toast}
          <button className="icon" onClick={() => setToast('')}>
            <X size={15} />
          </button>
        </div>
      )}
    </AppContext.Provider>
  )
}
function LoginScreen({ notice = '' }: { notice?: string }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  return <div className="loading">
    <img src="/logo.svg" alt="BIS" />
    <form className="account-login stack" onSubmit={async e => {
      e.preventDefault()
      if (pending) return
      setPending(true); setError('')
      try {
        const state = await loginAccount(username, password)
        setPassword('')
        root.render(<App initial={state} />)
      } catch (e) {
        setError((e as Error).message); setPassword('')
      } finally { setPending(false) }
    }}>
      <h2>Вход в BIS</h2>
      <p>Войдите в аккаунт, который создал администратор. Этот режим работает локально.</p>
      {notice && <p role="status" className="notice">{notice}</p>}
      {error && <p role="alert" className="notice issue">{error}</p>}
      <label>Имя пользователя<input required maxLength={64} value={username} autoComplete="username" onChange={e => setUsername(e.target.value)} /></label>
      <label>Пароль<input required type="password" maxLength={128} value={password} autoComplete="current-password" onChange={e => setPassword(e.target.value)} /></label>
      <button className="btn primary" disabled={pending || !username || !password}>{pending ? 'Входим…' : 'Войти'}</button>
    </form>
  </div>
}
const root = createRoot(document.getElementById('root')!)
function showLogin(notice = '') { try { sessionStorage.removeItem('bis.chat.v1') } catch { /* storage unavailable */ } root.render(<LoginScreen key={notice} notice={notice} />) }
window.addEventListener('bis-auth-expired', () => showLogin('Сессия истекла или отозвана. Войдите заново.'))
if (accountMode && !accountSession()) showLogin()
else {
  root.render(<div className="loading"><img src="/logo.svg" />Открываем проект…</div>)
  start().then(s => root.render(<App initial={s} />)).catch((e: Error) => {
    if (accountMode && !accountSession()) showLogin('Войдите заново.')
    else root.render(<div className="loading">{e.message}<button className="btn" onClick={() => location.reload()}>Повторить</button></div>)
  })
}
