import { useEffect, useState, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import {
  ChevronsUpDown,
  Plug,
  LoaderCircle,
  PanelLeft,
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
  sharedOutputBlocked,
  describe,
  download,
  nav,
  request,
  uploadRequest,
  start,
  useApp,
  type State,
  type Page,
  type Layer,
  type ChatTurn,
  type Outcome,
  type Context,
  type UploadJob,
} from './model'
import { Canvas, Composer } from './Graph'
import { Panels } from './Panels'
import { Orders } from './Pages'
import { Bases } from './Bases'
import '@fontsource-variable/inter'
import '@xyflow/react/dist/style.css'
import './style.css'
import './workflow.css'

function Sidebar({onCollapse}:{onCollapse:()=>void}) {
  const { p, page, state, go, open, uploads } = useApp()
  const loading = uploads.some(j => j.status === 'queued' || j.status === 'processing')
  const pinned = p.blocks.filter((b) => b.pinned)
  return (
    <aside>
      <div className="brand">
        <img src="/logo.svg" />
        <span className="brand-name">{acceptance ? 'BIS · Приёмка' : labMode ? 'BIS · Стенд' : 'СтройСвод'}</span>
        <button type="button" className="icon sidebar-hide" title="Скрыть боковую панель" aria-label="Скрыть боковую панель" onClick={onCollapse}><PanelLeft size={18}/></button>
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
          const n = key === 'orders' ? p.drafts.length : 0
          return (
            <button key={key} className={(page === key ? 'active ' : '') + (key === 'bases' ? 'base-launch' : '')} title={title} aria-current={page === key ? 'page' : undefined} onClick={() => go(key)}>
              <Icon />
              {title}
              {key === 'bases' && loading && <LoaderCircle className="spin nav-upload-light" size={15} data-testid="bases-loading" aria-label="Идёт загрузка документов"/>}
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
      <button className="help connect-entry" onClick={() => open({ type: 'integrations' })}>
        <Plug />
        Подключение ИИ {state.connected && <i aria-label="Есть подключения" />}
      </button>
      {accountMode && <button className="help" onClick={() => open({ type: 'collaboration' })}>Совместная работа</button>}
      {accountMode && <button className="help" onClick={async () => {
        let message = 'Вы вышли из аккаунта.'
        try { await request('/auth/logout', 'POST') }
        catch { message = 'Локальная сессия удалена. Отзыв на сервере не подтверждён.' }
        clearAccountSession()
        showLogin(message)
      }}>Выйти из аккаунта</button>}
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
function App({ initial, historyOwner }: { initial: State; historyOwner: string }) {
  const [state, setState] = useState(initial)
  const [page, setPage] = useState<Page>('canvas')
  const [layers, setLayers] = useState<Layer[]>([])
  const [toast, setToast] = useState('')
  const [busy, setBusy] = useState(0)
  // Loopback single-owner browser history survives closing the tab. Account
  // mode still uses sessionStorage, never persistent cross-login history.
  const chatKey = 'bis.chat.v2'
  const chatStorage = historyOwner && !accountMode && ['127.0.0.1','localhost','[::1]'].includes(location.hostname)
    ? localStorage : sessionStorage
  const chatSession = useRef(sessionKey())
  const [chats, setChats] = useState<Record<string, ChatTurn[]>>(() => {
    try {
      const stored = JSON.parse(chatStorage.getItem(chatKey) || 'null')
      // A pre-update history in the same session may be migrated only for
      // project IDs actually returned by the authenticated server.
      const saved = stored?.owner === historyOwner ? stored.turns : !stored
        ? JSON.parse(sessionStorage.getItem('bis.chat.v1') || '{}') : {}
      const allowed = new Set(initial.projects.map(item=>item.id))
      allowed.add(initial.project.id)
      if (hasSharedSources(initial)) allowed.delete(initial.project.id)
      return saved && typeof saved === 'object' && !Array.isArray(saved)
        ? Object.fromEntries(Object.entries(saved).filter(([id,turns]) => allowed.has(id) && Array.isArray(turns))) as Record<string, ChatTurn[]> : {}
    } catch { return {} }
  })
  const chatRunning = useRef(false)
  const [chatBusy,setChatBusy] = useState(false)
  const [draftTexts, setDraftTexts] = useState<Record<string,string>>({})
  const privateChatProjects = useRef(new Set<string>())
  useEffect(() => {
    if (hasSharedSources(state)) privateChatProjects.current.add(state.project.id)
    if (sessionKey() !== chatSession.current) {
      setChats({})
      return
    }
    try {
      const allowed = new Set(state.projects.map(item=>item.id))
      allowed.add(state.project.id)
      const turns = Object.fromEntries(Object.entries(chats)
        .filter(([project]) => allowed.has(project) && !privateChatProjects.current.has(project))
        .slice(-12).map(([project, items]) => [project, items.slice(-30).map(t => t.pending
          ? {...t, pending:false, error:'Ответ не получен. Проверьте список поручений перед повторной отправкой.'} : t)]))
      chatStorage.setItem(chatKey, JSON.stringify({owner:historyOwner,turns}))
      sessionStorage.removeItem('bis.chat.v1')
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
  const receiptVersions = useRef<Record<string,number>>({})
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
      markUpload(job.id, {status: 'processing', phase:'sending', transferred:0})
      const data = new FormData()
      data.set('file', file)
      const serverJob = crypto.randomUUID()
      const progressPath = '/p/' + encodeURIComponent(job.project) + '/uploads/' + serverJob + '/progress'
      let finished = false
      const current = () => !finished && live.current && sessionKey() === queueSession.current
      const timer = window.setInterval(() => {
        if (current()) void request(progressPath).then(v => {
          if (current() && v.total) markUpload(job.id, {phase:'reading',transferred:100,processed:v.processed,total:v.total})
        }).catch(() => {})
      }, 1000)
      void uploadRequest('/p/' + encodeURIComponent(job.project) + '/upload?block=' + encodeURIComponent(job.block) + '&scope=' + encodeURIComponent(job.scope) + '&job=' + serverJob, data, percent => {
        if (current()) markUpload(job.id,{transferred:percent,phase:percent === 100 ? 'reading' : 'sending'})
      })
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
        .catch(err => { if (current()) markUpload(job.id,{status:'failed',error:err instanceof Error ? err.message : 'Ошибка обработки'}) })
        .finally(() => { finished = true; window.clearInterval(timer); runningUploads.current -= 1; pumpUploads() })
    }
  }
  const enqueueUploads: Context['enqueueUploads'] = (files, block, scope) => {
    if (!files.length) return false
    if (files.length > 100 || files.length + runningUploads.current + uploadQueue.current.length > 100) {
      tell('В очереди может быть не больше 100 файлов.');return false
    }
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
    return true
  }
  const dismissFailedUpload = (id: number) => setUploads(old=>old.filter(j=>j.id!==id||j.status!=='failed'))
  const file = async (path: string, name: string) => {
    try {
      download(await request(base + path, 'GET', undefined, true), name)
      return true
    } catch (err) {
      tell((err as Error).message)
      return false
    }
  }
  const command: Context['command'] = async (query, task, proposal, formChoice, stayInDraft = false, externalChannel) => {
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
    let receiving = true
    const sameSession = () => live.current && sessionKey() === issuedSession
    const applyState = (next: State) => {
      if (!sameSession()) return
      if (activeState.current.project.id === project && next.project.id === project
        && activeState.current.project.version <= next.project.version) activeState.current = next
      setState(prev => prev.project.id !== project || next.project.id !== project
        || prev.project.version > next.project.version ? prev : next)
    }
    type Recovered = {result:Outcome,version:number}
    const checkReceipt = async (): Promise<Recovered | undefined> => {
      if (!sameSession()) return
      try {
        const receipt = await request(base + '/command-result/' + id)
        if (receipt.state === 'done' && receipt.result && Number.isInteger(receipt.version) && sameSession())
          return {result:receipt.result as Outcome,version:receipt.version as number}
      } catch { /* Transient status failure is not a second execution. */ }
    }
    const recover = async (): Promise<{recovered: Recovered}> => {
      while (receiving && sameSession()) {
        await new Promise(resolve=>window.setTimeout(resolve, 2000))
        if (!receiving || !sameSession()) break
        const result = await checkReceipt()
        if (result && receiving && sameSession()) return {recovered:result}
      }
      return new Promise(()=>{})
    }
    const showRecovered = async ({result,version}: Recovered) => {
      receiptVersions.current[project]=Math.max(receiptVersions.current[project]||0,version)
      // Update the workspace before enabling a second command. Otherwise the
      // next quick follow-up could submit the obsolete project version.
      try { applyState(await request('/workspace','GET',undefined,false,12_000)) }
      catch { /* Receipt itself is authoritative; no second execution. */ }
      append({pending:false,result,notice:'Результат поручения получен с сервера.'})
    }
    try {
    const previous = chats[project]?.at(-1)?.result?.context
    const draftContext = chats[project]?.at(-1)?.result?.draftContext
    const pending = request(base+(externalChannel?'/integrations/command':'/command'), 'POST',
      { query, task, proposal, formChoice, context: previous || undefined, automatic: true,
        chatOutput: !stayInDraft, draftContext: draftContext || undefined,
        requestId:id, version:Math.max(p.version,receiptVersions.current[project]||0,
          activeState.current.project.id===project?activeState.current.project.version:0),
        ...(externalChannel?{channel:externalChannel,authorizeQueryTransfer:true}:{}) })
      .then((next:State)=>({next})).catch((error:unknown)=>({error}))
    const outcome = await Promise.race([pending,recover()])
    receiving = false
    if ('recovered' in outcome) {
      await showRecovered(outcome.recovered)
      return
    }
    if ('error' in outcome) {
      // A lost response may already have committed. Never blindly resend.
      const recovered=await checkReceipt()
      if (recovered) await showRecovered(recovered)
      else append({pending:false,error:outcome.error instanceof Error ? outcome.error.message : 'Ответ не получен. Проверьте список поручений.'})
      return
    }
    const next=outcome.next
    const result = next?.result
    if (!next || !result) {
      const recovered=await checkReceipt()
      if (recovered) await showRecovered(recovered)
      else append({pending:false,error:'Ответ не получен. Проверьте список поручений.'})
      return
    }
    applyState(next)
    const externalNotice=next.external ? ({validated:"Предложение внешней модели проверено ядром.",not_needed:"Задача решена ядром без внешнего запроса.",fallback:"Модель не дала допустимое предложение; использован локальный путь."} as Record<string,string>)[next.external.status] : undefined
    append({pending:false,result,notice:externalNotice})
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
    } catch (err) {
      append({pending:false,error:err instanceof Error ? err.message : 'Не удалось выполнить поручение. Проверьте список поручений.'})
    } finally { receiving=false; chatRunning.current = false; if (live.current) setChatBusy(false) }
  }
  // The inline form choice uses the same authorized, versioned edit as the
  // advanced editor, followed by an ordinary command for this draft. A fresh
  // server-issued chat receipt is required before exposing a new Word/reply.
  const chooseDraftForm: Context['chooseDraftForm'] = async (draftId, templateId) => {
    if (busy || chatRunning.current || sharedOutputBlocked(state)) return
    const draft = p.drafts.find(d=>d.id===draftId)
    const template = draft?.templates.find(t=>t.id===templateId)
    if (!draft || !template || draft.stage==='paused' || draft.artifact.sha256) return
    const issuedSession = sessionKey(), project = p.id
    chatRunning.current=true
    setChatBusy(true)
    let next: State | undefined
    try {
      next=await save('/orders?key='+encodeURIComponent(draftId)+'&version='+p.version, {
        type:draft.type,query:draft.query,template:template.id,record:draft.record,
        block:draft.block,selections:draft.selections,organization:draft.organization,
        partial:draft.partial,authority:draft.authority,
        ...(draft.type==='correspondence'?{correspondenceText:draft.correspondenceText||'',templateRevision:template.revision||''}:{})
      })
    } finally {
      chatRunning.current=false
      if (live.current) setChatBusy(false)
    }
    if (!next || !live.current || sessionKey()!==issuedSession || activeState.current.project.id!==project || next.project.id!==project) return
    const changed=next.project.drafts.find(d=>d.id===draftId)
    if (!changed || changed.activeTemplate!==template.id) { tell('Форма больше недоступна. Повторите поручение.'); return }
    // Do not use the pre-edit project revision in the follow-up request.
    receiptVersions.current[project]=Math.max(receiptVersions.current[project]||0,next.project.version)
    if (activeState.current.project.version<=next.project.version) activeState.current=next
    // With a selected stationery and no text, retry the original creation
    // question to give the existing drafting pipeline a chance to write it.
    // Every other case retries only this explicit draft, without granting
    // permission to create a partial document or changing its scope.
    if (changed.type==='correspondence' && !changed.correspondenceText && next.project.activeTask===draftId) {
      await command(changed.query)
    } else {
      await command('Повтори сборку',draftId)
    }
  }
  useEffect(() => {
    function keys(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        close()
        if (innerWidth < 1060) setToggle(false)
      }
    }
    window.addEventListener('keydown', keys)
    return () => window.removeEventListener('keydown', keys)
  }, [])
  const connected = (v: boolean) =>
    setState((prev) => (prev.project.id === p.id ? { ...prev, connected: v } : prev))
  const setChatText: Context['setChatText'] = (value) => setDraftTexts(old => ({ ...old, [p.id]: typeof value === 'function' ? value(old[p.id] || '') : value }))
  const value = { chat: chats[p.id] || [], chatBusy, chatText: draftTexts[p.id] || '', setChatText, connected, state, p, base, page, go, open, close, tell, save, file, command, chooseDraftForm, busy: !!busy, uploads, enqueueUploads, dismissFailedUpload }
  return (
    <AppContext.Provider value={value}>
      <div className={'app ' + (toggle ? 'toggled' : '')}>
        <div className="shade" onClick={() => setToggle(false)} />
        <Sidebar onCollapse={()=>setToggle(v=>!v)} />
        <main>
          <button type="button" className="icon sidebar-reopen" title="Меню" aria-label="Показать боковую панель" onClick={()=>setToggle(v=>!v)}><PanelLeft size={20}/></button>
          {page === 'canvas' ? (
            <Canvas key={p.id} />
          ) : page === 'orders' ? (
            <Orders />
          ) : (
            <Bases key={p.id} />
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
        await renderApp(state)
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
async function renderApp(initial: State) {
  // The persistent tag contains no bearer token or token prefix.
  const issued = sessionKey()
  let historyOwner = ''
  try {
    if (issued && crypto.subtle) {
      const digest = await crypto.subtle.digest('SHA-256',new TextEncoder().encode(issued))
      historyOwner = Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('')
    }
  } catch { /* Fall back to same-tab storage on an insecure origin. */ }
  if (sessionKey() === issued) root.render(<App initial={initial} historyOwner={historyOwner} />)
}
function showLogin(notice = '') { try { sessionStorage.removeItem('bis.chat.v1'); sessionStorage.removeItem('bis.chat.v2') } catch { /* storage unavailable */ } root.render(<LoginScreen key={notice} notice={notice} />) }
window.addEventListener('bis-auth-expired', () => showLogin('Сессия истекла или отозвана. Войдите заново.'))
if (accountMode && !accountSession()) showLogin()
else {
  root.render(<div className="loading"><img src="/logo.svg" />Открываем проект…</div>)
  start().then(renderApp).catch((e: Error) => {
    if (accountMode && !accountSession()) showLogin('Войдите заново.')
    else root.render(<div className="loading">{e.message}<button className="btn" onClick={() => location.reload()}>Повторить</button></div>)
  })
}
