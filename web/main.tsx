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
  type Context,
} from './model'
import { Canvas } from './Graph'
import { Panels } from './Panels'
import { Documents, Orders, Specification } from './Pages'
import '@fontsource-variable/inter'
import '@xyflow/react/dist/style.css'
import './style.css'
import './workflow.css'

function Sidebar() {
  const { p, page, state, go, open } = useApp()
  const pending = p.docs.filter((d) => d.status === 'review').length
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
              : key === 'review'
                ? pending
                : key === 'orders'
                  ? p.drafts.length
                  : 0
          return (
            <button key={key} className={page === key ? 'active' : ''} onClick={() => go(key)}>
              <Icon />
              {title}
              {n > 0 && <span className={'counter ' + (key === 'review' ? 'amber' : '')}>{n}</span>}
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
  const [toggle, setToggle] = useState(false)
  const timer = useRef<number>(0)
  const p = state.project,
    base = '/p/' + p.id
  const tell = (s: string) => {
    setToast(s)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setToast(''), 4000)
  }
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
  const save: Context['save'] = async (path, data, method = 'POST') => {
    setBusy((n) => n + 1)
    try {
      const next: State = await request(path.startsWith('@') ? path.slice(1) : base + path, method, data)
      setState((prev) =>
        prev.project.id === next.project.id && prev.project.version > next.project.version
          ? prev
          : prev.project.id !== p.id && next.project.id === p.id
            ? prev
            : next,
      )
      return next
    } catch (err) {
      tell((err as Error).message)
    } finally {
      setBusy((n) => n - 1)
    }
  }
  const file = async (path: string, name: string) => {
    try {
      download(await request(base + path, 'GET', undefined, true), name)
    } catch (err) {
      tell((err as Error).message)
    }
  }
  const command: Context['command'] = async (query, task, proposal, formChoice) => {
    if (busy || !query.trim()) return
    const next = await save('/command', { query, task, proposal, formChoice, automatic: true, version: p.version })
    const result = next?.result
    if (!next || !result) return
    const draft = next.project.drafts.find((d) => d.id === result.draft)
    if (result.kind === 'spec') return go('spec')
    if (result.kind === 'search') return open({ type: 'search', query })
    if (draft) {
      if (result.kind === 'download' && draft.artifact.sha256)
        await file('/orders/' + draft.id + '/word', 'Черновик · ' + draft.title + '.docx')
      if (result.kind === 'package' && draft.artifact.sha256)
        await file('/orders/' + draft.id + '/package', 'ПТО · ' + draft.title + '.zip')
      if (result.answer) tell(result.answer)
      const layers: Layer[] = [{ type: 'draft', id: draft.id }]
      if (result.focus)
        layers.push({
          type: 'document',
          id: result.focus.doc,
          ref: result.focus.ref,
          field: result.focus.field,
        })
      setLayers(layers)
    } else open({ type: 'answer', query, outcome: result })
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
  const value = { connected, state, p, base, page, go, open, close, tell, save, file, command, busy: !!busy }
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
function showLogin(notice = '') { root.render(<LoginScreen key={notice} notice={notice} />) }
window.addEventListener('bis-auth-expired', () => showLogin('Сессия истекла или отозвана. Войдите заново.'))
if (accountMode && !accountSession()) showLogin()
else {
  root.render(<div className="loading"><img src="/logo.svg" />Открываем проект…</div>)
  start().then(s => root.render(<App initial={s} />)).catch((e: Error) => {
    if (accountMode && !accountSession()) showLogin('Войдите заново.')
    else root.render(<div className="loading">{e.message}<button className="btn" onClick={() => location.reload()}>Повторить</button></div>)
  })
}
