import { useEffect, useState } from 'react'
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  Check,
  Copy,
  FileSearch,
  KeyRound,
  LoaderCircle,
  MessagesSquare,
  Plug,
  Plus,
  RefreshCw,
  Send,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import { tasks } from './Workflow'
import { Modal } from './Panels'
import { request, useApp, fmt, acceptance, accountMode, type Result } from './model'
import { LocalAISettings } from './LocalAISettings'
import './integrations.css'

type Protocol = 'chat' | 'responses' | 'anthropic' | 'mcp'
type Limits = { calls: number | null; inputRate: number | null; outputRate: number | null }
type Usage = Limits & {
  total: number
  finished: number
  failed: number
  measured: number
  priced: number
  prompt: number | null
  response: number | null
  estimate: number | null
  latency: number | null
  structured: boolean | null
}
type Link = { id: string; label: string; model: string; protocol: Protocol; url: string; usage?: Usage }
type Permission = 'submit' | 'answer' | 'search'
type Agent = { id: string; label: string; expires: number; scopes: Permission[] }
type Config = {
  links: Link[]
  agents: Agent[]
  presets: [string, Protocol, string, string][]
  hosts: string[]
}
type Tool = {
  name: string
  description: string
  schema: { properties?: Record<string, { type?: string; description?: string }>; required?: string[] }
}
type Message = {
  id: string
  label: string
  direction: 'incoming' | 'outgoing' | 'tool' | 'model'
  question: string
  answer: string | null
  created: string
  sources: Result[]
}
type Panel = 'local' | 'chat' | 'links' | 'access'
type Excerpts = { version: number; sources: (Result & { choice: string })[] }
const permissions: Record<Permission, string> = {
  submit: 'Передавать задания в проект и читать ответы на них',
  answer: 'Получать назначенные задания и отвечать на них',
  search: 'Искать выдержки в проверенных документах проекта',
}
const tabs = {
  local: ['Локальный ИИ', Bot],
  chat: ['Поручения', MessagesSquare],
  links: ['Внешний ИИ (API)', Plug],
  access: ['MCP', KeyRound],
} as const
const methods: Record<Protocol, string> = {
  chat: 'OpenAI Chat Completions',
  responses: 'OpenAI Responses',
  anthropic: 'Anthropic Messages',
  mcp: 'MCP · Streamable HTTP',
}
function CopyButton({ value }: { value: string }) {
  const { tell } = useApp()
  return (
    <button
      type="button"
      className="icon"
      title="Скопировать"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(value)
          tell('Скопировано')
        } catch {
          tell('Выделите и скопируйте значение вручную')
        }
      }}
    >
      <Copy />
    </button>
  )
}
export function Integrations({ initial }: { initial: string }) {
  const { p, base, open, go, connected, command, tell, chatBusy } = useApp()
  const url = base + '/integrations'
  const [config, setConfig] = useState<Config>()
  const externalAllowed = !acceptance && !accountMode
  const [tab, setTab] = useState<Panel>(initial && externalAllowed ? 'chat' : 'local')
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false)
  const [channel, setChannel] = useState('')
  const [question, setQuestion] = useState(initial)
  const [sources, setSources] = useState<Excerpts>()
  const [choices, setChoices] = useState<string[]>([])
  const [messages, setMessages] = useState<Message[]>([])
  const [offset, setOffset] = useState(0)
  const [tools, setTools] = useState<Tool[] | null>(null)
  const [tool, setTool] = useState('')
  const [args, setArgs] = useState('{}')
  const [reply, setReply] = useState<Record<string, string>>({})
  const [adding, setAdding] = useState(false)
  const [verified, setVerified] = useState('')
  const [structured, setStructured] = useState(false)
  const [proposal, setProposal] = useState<string>()

  const [confirm, setConfirm] = useState('')
  const [secret, setSecret] = useState('')
  const [label, setLabel] = useState('')
  const [days, setDays] = useState(7)
  const [scopes, setScopes] = useState<Permission[]>(['answer'])
  const managedLinks = config?.links.filter(c => tab === 'access' ? c.protocol === 'mcp' : c.protocol !== 'mcp') || []
  const managedPresets = config?.presets.filter(c => tab === 'access' ? c[1] === 'mcp' : c[1] !== 'mcp') || []
  const link = config?.links.find((c) => c.id === channel)
  const allowedAgents = (config?.agents || []).filter(
    (a) => a.expires > Date.now() / 1000 && a.scopes.includes('answer'),
  )
  const agent = allowedAgents.find((a) => a.id === channel)
  const selected = tools?.find((t) => t.name === tool)
  const mcp = link?.protocol === 'mcp'
  const hasChannel = !!link || !!agent
  async function work(fn: () => Promise<void>) {
    if (busy) return
    setError('')
    setBusy(true)
    try {
      await fn()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  async function load() {
    const data: Config = await request(url)
    setConfig(data)
    connected(!!data.links.length)
    return data
  }
  function pick(id: string) {
    setProposal(undefined)
    setChannel(id)
    setSources(undefined)
    setTools(null)
    setTool('')
    setArgs('{}')
    setError('')
    setConfirm('')
  }
  function switchTab(next: Panel) {
    setTab(next)
    setError('')
    setConfirm('')
    setAdding(false)
    setSecret('')
  }
  useEffect(() => {
    if (!externalAllowed) return
    work(async () => {
      const data = await load()
      const first =
        data.links.find((l) => l.protocol !== 'mcp') ||
        data.agents.find((a) => a.expires > Date.now() / 1000 && a.scopes.includes('answer')) ||
        data.links[0]
      if (first) pick(first.id)
    })
  }, [])
  async function history(skip = offset) {
    setMessages(await request(url + '/messages?offset=' + skip))
  }
  useEffect(() => {
    if (!externalAllowed || tab !== 'chat') return
    let active = true
    const update = async () => {
      try {
        const result = await request(url + '/messages?offset=' + offset)
        if (active) setMessages(result)
      } catch (e) {
        if (active) setError((e as Error).message)
      }
    }
    update()
    const timer = window.setInterval(() => {
      if (!document.hidden) update()
    }, 10000)
    return () => {
      active = false
      window.clearInterval(timer)
    }
  }, [offset, tab])
  function chooseTool(t?: Tool) {
    setTool(t?.name || '')
    setArgs(JSON.stringify(Object.fromEntries((t?.schema.required || []).map((key) => [key, ''])), null, 2))
  }
  const inspect = (item: Link) =>
    work(async () => {
      const info = await request(url + '/links/' + item.id + '/check', 'POST')
      if (item.protocol === 'mcp') {
        pick(item.id)
        setTools(info.tools)
        chooseTool(info.tools[0])
        switchTab('chat')
      } else {
        setStructured(!!info.capabilities?.intent_json)
        setVerified(item.id)
        await load()
      }
    })
  const send = () =>
    work(async () => {
      let values
      if (mcp) {
        try {
          values = JSON.parse(args)
        } catch {
          throw new Error('В параметрах инструмента требуется JSON.')
        }
        if (!values || typeof values !== 'object' || Array.isArray(values))
          throw new Error('Параметры должны быть объектом JSON.')
      }
      await request(url + '/send', 'POST', {
        channel,
        question: mcp ? tool : question,
        version: sources?.version,
        selected: sources ? choices : [],
        tool: mcp ? tool : '',
        arguments: values,
      })
      setProposal(undefined)
      setQuestion('')
      setSources(undefined)
      setOffset(0)
      await history(0)
      if (link && !mcp) await load()
    })
  const remove = (path: string, id: string) =>
    work(async () => {
      if (confirm !== id) {
        setConfirm(id)
        return
      }
      await request(url + path + id, 'DELETE')
      const next = await load()
      if (channel === id) pick(next.links[0]?.id || '')
      setConfirm('')
    })
  return (
    <Modal title="Подключение ИИ">
      <div className="integrations">
        <div className="project-line">
          <ShieldCheck />
          Текущий проект · {p.blocks[0].name}
        </div>
        <div className="tabbar">
          {(Object.keys(tabs) as Panel[]).map((key) => {
            const [name, Icon] = tabs[key]
            return (
              <button
                key={key}
                disabled={busy && key !== 'local'}
                className={tab === key ? 'current' : ''}
                onClick={() => switchTab(key)}
              >
                <Icon />
                {name}
              </button>
            )
          })}
        </div>
        {error && (
          <div role="alert" className="notice">
            {error}
          </div>
        )}
        {busy && (
          <div className="busy" role="status">
            <LoaderCircle className="spin" />
            Обработка запроса…
          </div>
        )}
        {tab === 'local' && <div className="stack modal-scroll"><LocalAISettings /></div>}
        {!externalAllowed && tab !== 'local' && <div className="stack modal-scroll"><h3>{tab==='access'?'MCP':'Внешний ИИ (API)'}</h3><p className="notice">В тестовом режиме без входа и режиме совместных аккаунтов внешние подключения отключены. Локальная модель остаётся доступной. Настройка внешних ключей доступна в отдельном разрешённом режиме приложения.</p></div>}
        {config && externalAllowed && tab !== 'local' && (
          <div className="stack modal-scroll">
            {tab === 'chat' && (
              <>
                {config.links.length + allowedAgents.length > 0 ? (
                  <div className="stack">
                    <label>
                      Получатель
                      <select
                        aria-label="Получатель"
                        disabled={busy}
                        value={channel}
                        onChange={(e) => pick(e.target.value)}
                      >
                        <option value="">Выберите подключение</option>
                        {config.links.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.label} · {c.model || 'Инструменты MCP'}
                          </option>
                        ))}
                        {allowedAgents.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.label} · Агент MCP
                          </option>
                        ))}
                      </select>
                    </label>
                    {mcp && link ? (
                      <>
                        <button className="btn" disabled={busy} onClick={() => inspect(link)}>
                          <RefreshCw />
                          Получить инструменты
                        </button>
                        {tools &&
                          (!tools.length ? (
                            <p>Сервер не предложил инструментов.</p>
                          ) : (
                            <>
                              <label>
                                Инструмент
                                <select
                                  disabled={busy}
                                  value={tool}
                                  onChange={(e) => chooseTool(tools.find((t) => t.name === e.target.value))}
                                >
                                  {tools.map((t) => (
                                    <option key={t.name}>{t.name}</option>
                                  ))}
                                </select>
                              </label>
                              {selected && (
                                <>
                                  <p>{selected.description}</p>
                                  <details>
                                    <summary>Формат параметров</summary>
                                    <pre>{JSON.stringify(selected.schema, null, 2)}</pre>
                                  </details>
                                </>
                              )}
                              <label>
                                Параметры JSON
                                <textarea
                                  value={args}
                                  disabled={busy}
                                  rows={5}
                                  onChange={(e) => setArgs(e.target.value)}
                                />
                              </label>
                              <p>
                                Сервер получит параметры инструмента. Проверьте их до запуска, инструмент
                                может изменять данные.
                              </p>
                            </>
                          ))}
                      </>
                    ) : (
                      <>
                        <label>
                          Вопрос или поручение
                          <textarea
                            value={question}
                            maxLength={2000}
                            disabled={busy}
                            placeholder="Например, кто отвечает за монтаж опоры?"
                            rows={3}
                            onChange={(e) => {
                              setProposal(undefined)
                              setQuestion(e.target.value)
                              setSources(undefined)
                            }}
                          />
                        </label>
                        {link && (
                          <>
                            <button
                              disabled={busy || !question.trim()}
                              className="btn"
                              onClick={() =>
                                sources
                                  ? setSources(undefined)
                                  : work(async () => {
                                      setChoices([])
                                      setSources(await request(url + '/context', 'POST', { question }))
                                    })
                              }
                            >
                              <FileSearch />
                              {sources ? 'Убрать выдержки' : 'Подобрать выдержки проекта'}
                            </button>
                            {sources && (
                              <div className="stack evidence">
                                <b>
                                  {sources.sources.length
                                    ? 'Отметьте выдержки для отправки'
                                    : 'Подходящих выдержек нет'}
                                </b>
                                {sources.sources.map((s) => (
                                  <label className="tick" key={s.choice}>
                                    <input
                                      type="checkbox"
                                      checked={choices.includes(s.choice)}
                                      disabled={busy}
                                      onChange={(e) =>
                                        setChoices(
                                          e.target.checked
                                            ? [...choices, s.choice]
                                            : choices.filter((id) => id !== s.choice),
                                        )
                                      }
                                    />
                                    <span>
                                      <small>
                                        {s.name} · {s.ref}
                                      </small>
                                      {s.text}
                                    </span>
                                  </label>
                                ))}
                              </div>
                            )}
                            <p>
                              На {new URL(link.url).host} отправится{' '}
                              {sources && choices.length
                                ? 'вопрос и текст выбранных выдержек'
                                : 'только введённый текст'}
                              . Проверьте данные. Запрос может быть платным.
                            </p>
                          </>
                        )}
                        {agent && (
                          <p>
                            Агент с этим ключом сможет забрать поручение через MCP. Ответ появится в журнале.
                          </p>
                        )}
                      </>
                    )}
                    <button
                      className="btn primary"
                      disabled={busy || !hasChannel || (mcp ? !tool : !question.trim())}
                      onClick={send}
                    >
                      <Send />
                      {mcp ? 'Вызвать инструмент' : agent ? 'Передать поручение' : 'Отправить модели'}
                    </button>
                    {link && !mcp && !sources && question.length<=600 && <><button className="btn primary" disabled={busy||chatBusy||!question.trim()} onClick={()=>{go('orders');void command(question,undefined,undefined,undefined,false,link.id)}}><Bot/>Выполнить через внешний ИИ в BIS</button><small>В API передаётся только введённый текст. Документы и проверка результата остаются внутри BIS. Запрос может быть платным.</small></>}
                    {link?.usage?.structured === false && (
                      <small>
                        Модель отвечает текстом. Выбор действия доступен в локальной строке поручения.
                      </small>
                    )}
                    {link &&
                      !mcp &&
                      link.usage?.structured !== false &&
                      !sources &&
                      question.length <= 600 && (
                        <>
                          <button
                            className="btn"
                            disabled={busy || !question.trim()}
                            onClick={() =>
                              work(async () => {
                                setProposal(undefined)
                                const suggestion = await request(
                                  url + '/links/' + link.id + '/interpret',
                                  'POST',
                                  { question },
                                )
                                setProposal(suggestion.intent || '')
                                await load()
                              })
                            }
                          >
                            Спросить модель о цели поручения
                          </button>
                          <small>
                            Один запрос с текстом вопроса без документов. Вы сами подтверждаете предложенное
                            действие.
                          </small>
                          {proposal !== undefined &&
                            (proposal ? (
                              <button
                                className="btn lab-btn"
                                disabled={busy}
                                onClick={() => command(question, undefined, proposal)}
                              >
                                Выполнить локально · {tasks[proposal]}
                              </button>
                            ) : (
                              <div className="notice">
                                Формат ответа не поддержан. Попробуйте локальный поиск.
                              </div>
                            ))}
                        </>
                      )}
                    {!mcp && (
                      <button
                        className="source"
                        disabled={busy || !question.trim()}
                        onClick={() => open({ type: 'search', query: question })}
                      >
                        Искать в проекте без отправки
                      </button>
                    )}
                  </div>
                ) : (
                  <div className="intro">
                    <span className="badge blue">
                      <Bot />
                    </span>
                    <h3>Подключите помощника</h3>
                    <p>Выберите модель для ответов на вопросы или подключите инструменты по MCP.</p>
                    <button
                      className="btn primary"
                      onClick={() => {
                        switchTab('links')
                        setAdding(true)
                      }}
                    >
                      <Plus />
                      Добавить подключение
                    </button>
                    <button className="source" onClick={() => switchTab('access')}>
                      Выдать доступ внешнему агенту <ArrowRight />
                    </button>
                  </div>
                )}
                <div className="row">
                  <h3>Журнал проекта</h3>
                  <button
                    className="icon"
                    disabled={busy}
                    title="Обновить журнал"
                    onClick={() => work(() => history())}
                  >
                    <RefreshCw />
                  </button>
                </div>
                {!messages.length && <p>На этой странице пока нет поручений и ответов.</p>}
                {messages.map((m) => (
                  <article key={m.id} className="exchange">
                    <small>
                      {m.label} · {fmt(m.created)} ·{' '}
                      {m.direction === 'incoming'
                        ? 'Входящее'
                        : m.direction === 'model'
                          ? 'ИИ'
                          : m.direction === 'tool'
                            ? 'Инструмент'
                            : 'Агент MCP'}
                    </small>
                    <b>{m.question}</b>
                    {m.answer ? (
                      <>
                        <div>{m.answer}</div>
                        {m.sources.map((r, i) => (
                          <button
                            key={i}
                            className="source"
                            onClick={() => open({ type: 'document', id: r.doc, ref: r.ref })}
                          >
                            [{i + 1}] {r.name} · {r.ref}
                          </button>
                        ))}
                        <small>Ответ для проверки. Данные проекта не изменены.</small>
                      </>
                    ) : m.direction === 'incoming' ? (
                      <>
                        <textarea
                          aria-label="Ответ агенту"
                          rows={2}
                          maxLength={16000}
                          value={reply[m.id] || ''}
                          onChange={(e) => setReply({ ...reply, [m.id]: e.target.value })}
                        />
                        <button
                          className="btn"
                          disabled={busy || !reply[m.id]?.trim()}
                          onClick={() =>
                            work(async () => {
                              await request(url + '/messages/' + m.id + '/reply', 'POST', {
                                answer: reply[m.id],
                              })
                              await history()
                            })
                          }
                        >
                          Ответить агенту
                        </button>
                      </>
                    ) : (
                      <span className="orange">Ожидает ответа</span>
                    )}
                  </article>
                ))}
                <div className="row">
                  {offset > 0 && (
                    <button className="source" onClick={() => setOffset(offset - 30)}>
                      Новее
                    </button>
                  )}
                  {messages.length === 30 && (
                    <button className="source" onClick={() => setOffset(offset + 30)}>
                      Ранее
                    </button>
                  )}
                </div>
              </>
            )}
            {(tab === 'links' || tab === 'access') && (
              <>
                {tab==='access'&&<h3>Подключение MCP-серверов</h3>}
                {!adding &&
                  managedLinks.map((c) => (
                    <div className="exchange" key={c.id}>
                      <div className="row">
                        <b>{c.label}</b>
                        <button
                          className="icon"
                          title="Удалить подключение"
                          onClick={() => remove('/links/', c.id)}
                        >
                          <Trash2 />
                        </button>
                      </div>
                      <small>
                        {methods[c.protocol]} · {c.model || new URL(c.url).host}
                      </small>
                      <small>{c.url}</small>
                      {c.usage && (
                        <Meter
                          info={c.usage}
                          busy={busy}
                          update={(value) =>
                            work(async () => {
                              await request(url + '/links/' + c.id + '/limits', 'POST', value)
                              await load()
                              tell('Лимит и тарифы сохранены')
                            })
                          }
                        />
                      )}
                      {verified === c.id && (
                        <small className="success">
                          <Check />
                          Ответ получен ·{' '}
                          {structured
                            ? 'формат цели подтверждён'
                            : 'только текст, формат цели не подтверждён'}
                        </small>
                      )}
                      {confirm === c.id ? (
                        <button
                          disabled={busy}
                          className="btn danger"
                          onClick={() => remove('/links/', c.id)}
                        >
                          Удалить ключ и подключение
                        </button>
                      ) : (
                        <div className="row wrap">
                          <button disabled={busy} className="btn" onClick={() => inspect(c)}>
                            {c.protocol === 'mcp' ? 'Инструменты' : 'Проверить API'}
                          </button>
                          <button
                            className="btn"
                            disabled={busy}
                            onClick={() => {
                              pick(c.id)
                              switchTab('chat')
                            }}
                          >
                            Выбрать <ArrowRight />
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                {tab==='links' && !adding && managedLinks.length > 0 && (
                  <p>
                    Проверка API отправляет короткий тестовый запрос без данных проекта. Провайдер может
                    списать оплату.
                  </p>
                )}
                {managedPresets.length>0 && (adding || (tab==='links' && !managedLinks.length)) ? (
                  <ConnectionForm
                    key={tab}
                    config={{...config,presets:managedPresets}}
                    busy={busy}
                    onSave={(values) =>
                      work(async () => {
                        const newLink = await request(url + '/links', 'POST', values)
                        await load()
                        pick(newLink.id)
                        setAdding(false)
                      })
                    }
                  />
                ) : (
                  <button className="btn primary" onClick={() => setAdding(true)}>
                    <Plus />
                    {tab==='access'?'Добавить MCP-сервер':'Добавить подключение'}
                  </button>
                )}
              </>
            )}
            {tab === 'access' && (
              <>
                <h3>Доступ внешних агентов</h3>
                <p>
                  Подключите внешний клиент к СтройСводу по MCP Streamable HTTP. Для каждого агента создайте
                  отдельный ключ.
                </p>
                <div className="copy-row">
                  <code>{location.origin}/mcp/</code>
                  <CopyButton value={location.origin + '/mcp/'} />
                </div>
                <div className="notice">
                  <AlertTriangle size={16} /> Личное превью требует входа в облако. Внешнему клиенту нужен
                  доступный сервер с HTTPS.
                </div>
                {secret ? (
                  <div className="exchange">
                    <b>Скопируйте ключ сейчас</b>
                    <p>Укажите его в клиенте как Bearer-токен. После закрытия он больше не отображается.</p>
                    <div className="copy-row">
                      <input
                        aria-label="Новый ключ MCP"
                        type="password"
                        value={secret}
                        readOnly
                        onFocus={(e) => e.target.select()}
                      />
                      <CopyButton value={secret} />
                    </div>
                    <button className="btn" onClick={() => setSecret('')}>
                      Готово
                    </button>
                  </div>
                ) : (
                  <>
                    <label>
                      Название агента
                      <input
                        value={label}
                        maxLength={100}
                        onChange={(e) => setLabel(e.target.value)}
                        placeholder="Например, помощник ПТО"
                      />
                    </label>
                    <label>
                      Срок действия
                      <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
                        {[1, 7, 30, 90].map((n) => (
                          <option value={n} key={n}>
                            {n} {n === 1 ? 'день' : 'дней'}
                          </option>
                        ))}
                      </select>
                    </label>
                    {(Object.keys(permissions) as Permission[]).map((k) => (
                      <label className="tick" key={k}>
                        <input
                          type="checkbox"
                          checked={scopes.includes(k)}
                          onChange={(e) =>
                            setScopes(e.target.checked ? [...scopes, k] : scopes.filter((s) => s !== k))
                          }
                        />
                        {permissions[k]}
                      </label>
                    ))}
                    {scopes.includes('search') && (
                      <p>
                        Агент получит частично обезличенные выдержки. Разрешайте поиск только доверенным
                        клиентам.
                      </p>
                    )}
                    <button
                      className="btn primary"
                      disabled={!scopes.length || busy || !label.trim()}
                      onClick={() =>
                        work(async () => {
                          const grant = await request(url + '/grants', 'POST', { label, days, scopes })
                          setSecret(grant.token)
                          setLabel('')
                          await load()
                          if (scopes.includes('answer')) pick(grant.id)
                        })
                      }
                    >
                      <KeyRound />
                      Создать ключ MCP
                    </button>
                  </>
                )}
                {config.agents.map((a) => (
                  <div className="exchange" key={a.id}>
                    <b>{a.label}</b>
                    <small>
                      {a.expires * 1000 <= Date.now() ? 'Истёк' : 'Действует до'}{' '}
                      {fmt(new Date(a.expires * 1000).toISOString())}
                    </small>
                    {a.scopes.map((s) => (
                      <small key={s}>· {permissions[s]}</small>
                    ))}
                    <button className="btn danger" disabled={busy} onClick={() => remove('/grants/', a.id)}>
                      {confirm === a.id ? 'Подтвердить отзыв' : 'Отозвать ключ'}
                    </button>
                  </div>
                ))}
              </>
            )}
          </div>
        )}
      </div>
    </Modal>
  )
}

function ConnectionForm({
  config,
  busy,
  onSave,
}: {
  config: Config
  busy: boolean
  onSave: (data: Omit<Link, 'id'> & { secret: string }) => void
}) {
  const [index, setIndex] = useState(0)
  const [label, setLabel] = useState(config.presets[0][0])
  const [protocol, setProtocol] = useState<Protocol>(config.presets[0][1])
  const [url, setUrl] = useState(config.presets[0][2])
  const [model, setModel] = useState(config.presets[0][3])
  const [secret, setSecret] = useState('')
  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault()
        onSave({ label, protocol, url, model, secret })
      }}
    >
      <label>
        Сервис
        <select
          disabled={busy}
          value={index}
          onChange={(e) => {
            const i = Number(e.target.value)
            setIndex(i)
            setLabel(config.presets[i][0])
            setProtocol(config.presets[i][1])
            setUrl(config.presets[i][2])
            setModel(config.presets[i][3])
            setSecret('')
          }}
        >
          {config.presets.map((entry, i) => (
            <option key={i} value={i}>
              {entry[0]}
            </option>
          ))}
        </select>
      </label>
      <label>
        Имя подключения
        <input required value={label} maxLength={100} onChange={(e) => setLabel(e.target.value)} />
      </label>
      {!config.presets[index][2] && protocol !== 'mcp' && (
        <label>
          Формат API
          <select value={protocol} onChange={(e) => setProtocol(e.target.value as Protocol)}>
            {(['chat', 'responses', 'anthropic'] as Protocol[]).map((k) => (
              <option key={k} value={k}>
                {methods[k]}
              </option>
            ))}
          </select>
        </label>
      )}
      <label>
        Адрес запроса HTTPS
        <input
          type="url"
          required
          placeholder={
            protocol === 'mcp' ? 'https://example.org/mcp' : 'https://example.org/v1/chat/completions'
          }
          value={url}
          readOnly={!!config.presets[index][2]}
          onChange={(e) => {
            setUrl(e.target.value)
            setSecret('')
          }}
        />
      </label>
      {!config.presets[index][2] && (
        <details>
          <summary>Разрешённые домены</summary>
          <p>{config.hosts.join(', ')}</p>
          <p>Свой домен добавьте в STROYSVOD_API_HOSTS на сервере.</p>
        </details>
      )}
      {protocol !== 'mcp' && (
        <label>
          Модель
          <input
            required
            maxLength={150}
            value={model}
            placeholder="Идентификатор модели у провайдера"
            onChange={(e) => setModel(e.target.value)}
          />
        </label>
      )}
      <label>
        {protocol === 'mcp' ? 'Bearer-токен, если требуется' : 'Ключ API'}
        <input
          type="password"
          required={protocol !== 'mcp'}
          autoComplete="new-password"
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
      </label>
      <small>
        Ключ хранится на сервере в зашифрованном виде для этого проекта. Передача данных провайдеру начинается
        при проверке или отправке запроса.
      </small>
      <button className="btn primary" disabled={busy || !label.trim() || !url.trim()}>
        <Check />
        Сохранить подключение
      </button>
    </form>
  )
}

function Meter({ info, busy, update }: { info: Usage; busy: boolean; update: (limits: Limits) => void }) {
  return (
    <details className="map-panel">
      <summary>
        Расход за сегодня · {info.total}
        {info.calls === null ? ' запросов' : ' из ' + info.calls}
      </summary>
      <p>
        За сутки по UTC. В лимит входят проверка подключения, распознавание цели, вопросы и неудачные попытки.
      </p>
      {info.total > 0 && (
        <>
          <p>
            Ошибок · {info.failed} · Без завершения · {info.total - info.finished} · Среднее время ·{' '}
            {info.latency === null ? 'нет данных' : info.latency + ' мс'}
          </p>
          <p>
            {info.measured
              ? 'Токены по ' +
                info.measured +
                ' из ' +
                info.total +
                ' обращений · вход ' +
                info.prompt +
                ' · выход ' +
                info.response
              : 'Провайдер не сообщил число токенов.'}
          </p>
        </>
      )}
      <p>
        {info.estimate === null
          ? 'Оценка стоимости недоступна.'
          : 'Оценка для ' +
            info.priced +
            ' из ' +
            info.total +
            ' обращений · ' +
            info.estimate.toLocaleString('ru', { maximumFractionDigits: 8 }) +
            ' USD'}
      </p>
      <p>
        В расчёт входят входные и выходные токены по вашему тарифу на момент запроса. Провайдер может
        учитывать кеширование и дополнительные услуги отдельно.
      </p>
      {info.structured !== null && (
        <p>
          Последняя проверка API · {info.structured ? 'текст и формат цели подтверждены' : 'только текст'}.
          Изображения, длинный контекст и инструменты не проверялись.
        </p>
      )}
      <form
        className="stack"
        key={[info.calls, info.inputRate, info.outputRate].join('|')}
        onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          const number = (key: string) => (data.get(key) === '' ? null : Number(data.get(key)))
          update({ calls: number('calls'), inputRate: number('inputRate'), outputRate: number('outputRate') })
        }}
      >
        <label>
          Запросов в сутки
          <input
            name="calls"
            type="number"
            min="0"
            max="100000"
            defaultValue={info.calls ?? ''}
            placeholder="Без ограничения"
          />
        </label>
        <small>Ноль отключает запросы. Пустое поле снимает ограничение.</small>
        <label>
          USD за миллион входных токенов
          <input
            name="inputRate"
            type="number"
            min="0"
            max="100000"
            step="any"
            defaultValue={info.inputRate ?? ''}
          />
        </label>
        <label>
          USD за миллион выходных токенов
          <input
            name="outputRate"
            type="number"
            min="0"
            max="100000"
            step="any"
            defaultValue={info.outputRate ?? ''}
          />
        </label>
        <button className="btn" disabled={busy}>
          Сохранить лимит и тарифы
        </button>
      </form>
    </details>
  )
}
