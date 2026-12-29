import { useEffect, useMemo, useState, useRef } from 'react'
import {
  ReactFlow,
  getViewportForBounds,
  Background,
  BackgroundVariant,
  Handle,
  Position,
  ConnectionMode,
  useNodesState,
  useReactFlow,
  ReactFlowProvider,
  type Node,
  type NodeProps,
  useStore,
} from '@xyflow/react'
import {
  ArrowUp,
  Ellipsis,
  FileText,
  ChevronUp,
  Minimize2,
  Network,
  List,
  Mail,
  MapPin,
  Maximize,
  Minus,
  Paperclip,
  Plus,
  ScrollText,
  Table2,
  ClipboardCheck,
  Banknote,
} from 'lucide-react'
import { type Block, count, describe, useApp, hasSharedSources, sharedOutputBlocked } from './model'

type Card = Node<{ b: Block }, 'card'>
const anchors = ['l', 'r', 't', 'b'] as const
const anchorPositions = { l: Position.Left, r: Position.Right, t: Position.Top, b: Position.Bottom }
type Anchor = typeof anchors[number]
function blockSize(b: Block) {
  return b.type === 'project' ? { width: 272, height: 234 } : { width: 242, height: 126 }
}
function routedPort(a: Block, b: Block, aPos: {x:number;y:number} = a, bPos: {x:number;y:number} = b): string {
  const sa = blockSize(a), sb = blockSize(b)
  const dx = bPos.x + sb.width / 2 - aPos.x - sa.width / 2
  const dy = bPos.y + sb.height / 2 - aPos.y - sa.height / 2
  const vertical = Math.abs(dy) / (sa.height + sb.height) > Math.abs(dx) / (sa.width + sb.width)
  const side: Anchor = vertical ? (dy > 0 ? 'b' : 't') : (dx > 0 ? 'r' : 'l')
  const offset = !vertical && a.type === 'project' && Math.abs(dy) > 60 ? Math.sign(dy) : 0
  return side + offset
}
function CardNode({ data }: { data: NodeProps<Card>['data'] }) {
  const { p, open } = useApp(),
    b = data.b
  const [label, Icon, color] = describe(b)
  const project = b.type === 'project'
  const docs = project ? p.docs : p.docs.filter((d) => d.blocks.includes(b.id))
  const pending = docs.filter((d) => d.status === 'review').length
  const text =
    b.type === 'organization'
      ? b.name
      : {
          knowledge: 'Шаблоны и регламенты',
          pto: 'Исполнительная документация',
          object: 'Объект строительства',
          section: 'Участок',
          part: 'Подобъект',
          supply: 'Закупки и поставки',
          project: '',
        }[b.type]
  return (
    <div
      className={'card ' + (project ? 'project-card' : '')}
      data-card={b.id}
      role="button"
      aria-label={b.name}
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === 'Enter') open({ type: 'block', id: b.id })
      }}
    >
      {anchors.flatMap((a) =>
        (project && (a === 'l' || a === 'r') ? [-1, 0, 1] : [0]).map((k) => (
          <Handle
            key={a + k}
            id={a + k}
            className={
              p.links.some((l) => {
                const other = p.blocks.find(
                  (n) => n.id === (l.from === b.id ? l.to : l.to === b.id ? l.from : ''),
                )
                return other && (
                  (l.from === b.id ? l.sourcePort : l.targetPort) || routedPort(b, other)
                ) === a + k
              })
                ? 'linked'
                : ''
            }
            type="source"
            position={anchorPositions[a]}
            style={a === 'l' || a === 'r' ? { top: 50 + k * 29 + '%' } : { left: '50%' }}
          />
        )),
      )}
      <button
        className="icon more nodrag"
        title="Изменить блок"
        onClick={(e) => {
          e.stopPropagation()
          open({ type: 'edit', id: b.id })
        }}
      >
        <Ellipsis size={19} />
      </button>
      {project ? (
        <>
          <div className="art">
            <span>Проект</span>
          </div>
          <div className="root-text">
            <strong>{b.name}</strong>
            <div className="info">
              {b.kind && (
                <>
                  <MapPin />
                  <span className="city">{b.kind}</span>
                  <i />
                </>
              )}
              <FileText />
              {count(docs.length)}
            </div>
          </div>
        </>
      ) : (
        <>
          <div className="card-heading">
            <span className={'badge ' + color}>
              <Icon />
            </span>
            <strong>{b.type === 'organization' ? label : b.name}</strong>
          </div>
          <div className="card-desc">{text}</div>
          <div className="info">
            <FileText />
            {count(docs.length)}
            {pending > 0 && (
              <span title="Данные не проверены" className="small-pending">
                <i />
                {pending} не проверено
              </span>
            )}
          </div>
        </>
      )}
    </div>
  )
}
import { Voice } from './Voice'
import { ChatHistory } from './Chat'
const nodeTypes = { card: CardNode }
export function Composer({ full = false }: { full?: boolean }) {
  const { open, go, chat, command, busy: saving, chatBusy, p, state, chatText: text, setChatText: setText } = useApp()
  const busy = saving || chatBusy
  const blocked = sharedOutputBlocked(state)
  const hasShared = hasSharedSources(state)
  const hasActs = p.docs.some((d) => d.kind === 'aosr_form' && d.status === 'confirmed')
  const [expanded, setExpanded] = useState(full)
  const root = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const visible = full || expanded
  useEffect(() => {
    if (full) return
    const outside = (event: PointerEvent) => {
      if (root.current && event.target instanceof Element && event.target.closest('.canvas, .page') && !root.current.contains(event.target)) setExpanded(false)
    }
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') setExpanded(false) }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', escape)
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape) }
  }, [full])
  const submit = (query: string) => { setExpanded(true); void command(query) }
  const prefill = (value: string) => {
    setExpanded(true)
    setText(old => old.trim() ? old : value)
    input.current?.focus()
  }
  return (
    <div className={'composer ' + (full ? 'composer-full' : visible ? 'composer-expanded' : 'composer-collapsed')} ref={root}>
      {visible && <div className="chat-panel" id="assistant-panel">
        <div className="chat-panel-header"><b>Чат помощника</b><div className="chat-panel-actions">
          {!full && <><button type="button" className="icon" title="Открыть чат полностью" aria-label="Открыть чат полностью" onClick={() => go('orders')}><Maximize size={18}/></button><button type="button" className="icon" title="Свернуть чат" aria-label="Свернуть чат" onClick={() => setExpanded(false)}><Minimize2 size={18}/></button></>}
          {full && <button type="button" className="btn" onClick={() => go('canvas')}>К схеме</button>}
        </div></div>
        {chat.length ? <ChatHistory /> : <div className="chat-empty">Задайте вопрос или дайте поручение по проекту.</div>}
      </div>}
      {visible && hasShared && (
        <div className="shared-composer-note">
          {blocked
            ? 'Общие источники · создание и выдача черновиков заблокированы'
            : 'Общие источники · проверка оснований перед выдачей'}
          {' · '}
          <button onClick={() => open({ type: 'shared-library' })}>Библиотека</button>
        </div>
      )}
      {visible && <div className="shortcuts">
        {p.sample === 'terminal' && p.docs.length > 0 && !hasShared && p.docs.every(d => d.demoSource) ? (
          <>
            <button
              disabled={busy}
              onClick={() => submit('Какая сумма отведена на разработку котлована под фундамент Ф-2?')}
            >
              <Banknote />
              Котлован Ф-2
            </button>
            <button disabled={busy} onClick={() => submit('Стоимость котлована под фундамент Ф-20')}>
              <ClipboardCheck />
              Сверить Ф-20
            </button>
            <button
              disabled={blocked || busy}
              onClick={() => submit('Подготовь коммерческое предложение на устройство временной дороги')}
            >
              <Mail />
              Составить КП
            </button>
            <button disabled={blocked || busy} onClick={() => submit('Подготовь АОСР на устройство фундамента Ф-2')}>
              <FileText />
              АОСР на Ф-2
            </button>
          </>
        ) : hasActs ? (
          <>
            <button disabled={blocked || busy} onClick={() => p.sample && p.docs.length > 0 && !hasShared && p.docs.every(d => d.demoSource) ? submit('Подготовь АОСР') : prefill('Подготовь АОСР на ')}>
              <FileText />
              АОСР
            </button>
            <button
              disabled={blocked || busy}
              onClick={() => p.sample === "orbit" && p.docs.length > 0 && !hasShared && p.docs.every(d => d.demoSource) ? submit('Подготовь письмо заказчику о переносе сроков') : prefill("Составь письмо ")}
            >
              <Mail />
              Составить письмо
            </button>
            <button disabled={busy} onClick={() => submit('Проверь комплектность исполнительной документации')}>
              <ClipboardCheck />
              Комплектность
            </button>
            <button disabled={busy} onClick={() => submit('Какой у нас аванс по этому объекту?')}>
              <Banknote />
              Аванс
            </button>
          </>
        ) : (
          <>
            <button disabled={blocked || busy} onClick={() => p.sample === 'orbit' && p.docs.length > 0 && !hasShared && p.docs.every(d => d.demoSource) ? submit('Составить письмо о приостановлении работ') : prefill('Составь письмо ')}>
              <Mail />
              Составить письмо
            </button>
            <button disabled={blocked || busy} onClick={() => p.sample === 'orbit' && p.docs.length > 0 && !hasShared && p.docs.every(d => d.demoSource) ? submit('Подготовить акт монтажа опоры') : prefill('Подготовь акт ')}>
              <ScrollText />
              Подготовить акт
            </button>
            <button disabled={blocked || busy} onClick={() => p.sample && p.docs.length > 0 && !hasShared && p.docs.every(d => d.demoSource) ? submit('Подготовь АОСР') : prefill('Подготовь АОСР на ')}>
              <FileText />
              АОСР
            </button>
            <button disabled={hasShared || busy} onClick={() => submit('Собрать спецификацию')}>
              <Table2 />
              Собрать спецификацию
            </button>
          </>
        )}
      </div>}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (text.trim() && !busy) {
            submit(text.trim())
            setText('')
          }
        }}
      >
        {!visible && <button type="button" className="icon chat-reveal" title="Развернуть чат" aria-label="Развернуть чат" aria-expanded={visible} onClick={() => {setExpanded(true); input.current?.focus()}}><ChevronUp size={19}/>{chatBusy && <i className="chat-busy-dot"/>}</button>}
        <input
          ref={input}
          value={text}
          maxLength={600}
          onFocus={() => setExpanded(true)}
          onClick={() => setExpanded(true)}
          onChange={(e) => setText(e.target.value)}
          aria-label="Поручение"
          placeholder="Дайте поручение или задайте вопрос по проекту"
        />
        <button
          type="button"
          className="icon"
          title="Прикрепить документ"
          onClick={() => open({ type: 'upload' })}
        >
          <Paperclip size={19} />
        </button>
        <Voice write={(value) => { setExpanded(true); setText(value) }} onStart={() => setExpanded(true)} />
        <button className="icon send" disabled={busy || !text.trim()} title="Выполнить">
          <ArrowUp size={21} />
        </button>
      </form>
    </div>
  )
}
function Board() {
  const { p, open, save } = useApp()
  const [nodes, setNodes, onChange] = useNodesState<Card>([])
  const { zoomIn, zoomOut, setViewport, zoomTo } = useReactFlow()
  const zoom = useStore((s) => s.transform[2])
  const width = useStore((s) => s.width)
  const height = useStore((s) => s.height)
  function fit(duration = 280, blocks = p.blocks) {
    const x = Math.min(...blocks.map((b) => b.x)),
      y = Math.min(...blocks.map((b) => b.y))
    const bounds = {
      x,
      y,
      width: Math.max(...blocks.map((b) => b.x + (b.type === 'project' ? 272 : 242))) - x,
      height: Math.max(...blocks.map((b) => b.y + (b.type === 'project' ? 234 : 126))) - y,
    }
    const top = 64
    const bottom = width < 900 ? 106 : height < 740 ? 88 : 100
    const viewport = getViewportForBounds(
      bounds,
      width,
      Math.max(120, height - top - bottom),
      0.16,
      1.22,
      0.09,
    )
    setViewport({ ...viewport, y: viewport.y + top }, { duration })
  }
  useEffect(() => {
    setNodes(
      p.blocks.map((b) => ({
        id: b.id,
        type: 'card',
        position: { x: b.x, y: b.y },
        data: { b },
        width: b.type === 'project' ? 272 : 242,
        height: b.type === 'project' ? 234 : 126,
      })),
    )
  }, [p.blocks])
  useEffect(() => {
    if (width && height) requestAnimationFrame(() => fit(0))
  }, [width, height, p.blocks.length])
  const edges = useMemo(
    () =>
      p.links.flatMap((l, i) => {
        const s = nodes.find((n) => n.id === l.from),
          t = nodes.find((n) => n.id === l.to)
        if (!s || !t) return []
        return [
          {
            source: s.id,
            target: t.id,
            id: String(i),
            sourceHandle: l.sourcePort || routedPort(s.data.b, t.data.b, s.position, t.position),
            targetHandle: l.targetPort || routedPort(t.data.b, s.data.b, t.position, s.position),
            type: 'default',
            interactionWidth: 18,
          },
        ]
      }),
    [nodes, p.links],
  )
  return (
    <div className="board">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={onChange}
        minZoom={0.16}
        maxZoom={2}
        attributionPosition="bottom-right"
        nodesDraggable
        nodesConnectable
        elementsSelectable={false}
        deleteKeyCode={null}
        panOnDrag={[0, 1]}
        zoomOnDoubleClick={false}
        nodeClickDistance={4}
        connectionMode={ConnectionMode.Loose}
        onConnect={(c) => save('/links', [...p.links, { from: c.source, to: c.target, relation: 'связь', sourcePort: c.sourceHandle || undefined, targetPort: c.targetHandle || undefined }])}
        onEdgeClick={(_, e) => open({ type: 'link', id: e.id })}
        onNodeClick={(_, n) => open({ type: 'block', id: n.id })}
        onNodeDragStop={(_, n) =>
          save('/positions', [{ id: n.id, ...n.position }]).then((r) => {
            if (!r)
              setNodes((ns) =>
                ns.map((a) => (a.id === n.id ? { ...a, position: { x: n.data.b.x, y: n.data.b.y } } : a)),
              )
          })
        }
      >
        <Background variant={BackgroundVariant.Dots} color="#c9d4e6" gap={20} size={1.15} />
      </ReactFlow>
      <div className="tools zoom">
        <button onClick={() => zoomOut({ duration: 180 })} title="Отдалить">
          <Minus />
        </button>
        <button onClick={() => zoomTo(1, { duration: 180 })} title="Масштаб 100%">
          {Math.round(zoom * 100)}%
        </button>
        <button onClick={() => zoomIn({ duration: 180 })} title="Приблизить">
          <Plus />
        </button>
        <i />
        <button onClick={() => fit()} title="Показать всё">
          <Maximize />
        </button>
      </div>
    </div>
  )
}

function PhoneCards() {
  const { p, open } = useApp()
  return (
    <div className="phone-cards">
      {p.blocks.map((b) => {
        const [label, Icon, color] = describe(b)
        const docs = b.type === 'project' ? p.docs : p.docs.filter((d) => d.blocks.includes(b.id))
        return (
          <button key={b.id} onClick={() => open({ type: 'block', id: b.id })}>
            {b.type === 'project' ? (
              <img src="/building.svg" />
            ) : (
              <span className={'badge ' + color}>
                <Icon />
              </span>
            )}
            <div className="grow">
              <b>{b.type === 'organization' ? label : b.name}</b>
              <small>{b.type === 'organization' ? b.name : count(docs.length)}</small>
            </div>
            {docs.some((d) => d.status === 'review') && <i aria-label="Не проверено" />}
          </button>
        )
      })}
    </div>
  )
}
export function Canvas() {
  const [phone, setPhone] = useState(() => matchMedia('(max-width: 700px)').matches)
  const [list, setList] = useState(true)
  const { open } = useApp()
  useEffect(() => {
    const media = matchMedia('(max-width: 700px)')
    const resize = () => setPhone(media.matches)
    media.addEventListener('change', resize)
    return () => media.removeEventListener('change', resize)
  }, [])
  return (
    <div className={'canvas ' + (phone ? 'phone' : '')}>
      {!phone && <button className="btn primary canvas-add" title="Добавить блок" onClick={()=>open({type:'add'})}><Plus/><span>Добавить блок</span></button>}
      {phone && (
        <div className="mobile-header workspace-controls">
          <button className="btn" onClick={() => setList(!list)}>
            {list ? (
              <>
                <Network />
                Схема
              </>
            ) : (
              <>
                <List />
                Список
              </>
            )}
          </button>
          <button className="btn primary" title="Добавить блок" aria-label="Добавить блок" onClick={()=>open({type:'add'})}><Plus/>Добавить блок</button>
        </div>
      )}
      {phone && list ? (
        <PhoneCards />
      ) : (
        <ReactFlowProvider>
          <Board />
        </ReactFlowProvider>
      )}
      <Composer />
    </div>
  )
}
