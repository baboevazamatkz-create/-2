import { useState, useRef } from 'react'
import { createRoot } from 'react-dom/client'
import { Background, Controls, ReactFlow, type Edge, type Node } from '@xyflow/react'
import { Building2, FolderOpen, Download } from 'lucide-react'
import { blockTypes, describe, layout, download, type Block, type Link } from '../web/model'
import sample from '../tests/fixtures/project.json'
import '@xyflow/react/dist/style.css'
import '@fontsource-variable/inter'
import './viewer.css'

type Scheme = { project: { id?: string; name: string; city?: string }; blocks: Block[]; links: Link[] }
function load(data: Scheme) {
  const { project, blocks = [], links = [] } = data
  const root = {
    type: 'project' as const,
    id: project.id ?? 'root',
    name: project.name,
    kind: project.city || '',
    x: 0,
    y: 0,
    pinned: false,
  }
  if (!Array.isArray(blocks) || blocks.length >= 100 || !Array.isArray(links) || links.length > 300)
    throw Error()
  const all = [root, ...blocks]
  const ids = new Set(all.map((b) => b.id))
  if (
    ids.size !== all.length ||
    links.some(
      (l) => !ids.has(l.from) || !ids.has(l.to) || l.from === l.to || typeof (l.relation || '') !== 'string',
    )
  )
    throw Error()
  const positions = layout(all)
  const nodes: Node[] = all.map((b, i) => {
    if (
      !Object.hasOwn(blockTypes, b.type) ||
      typeof b.name !== 'string' ||
      !b.name.trim() ||
      b.name.length > 100 ||
      typeof b.id !== 'string' ||
      !b.id ||
      typeof (b.kind || '') !== 'string' ||
      (i && b.type === 'project')
    )
      throw Error()
    const [category, Icon, color] = describe(b)
    return {
      id: b.id,
      position: {
        x: Number.isFinite(b.x) ? b.x : positions[i].x,
        y: Number.isFinite(b.y) ? b.y : positions[i].y,
      },
      data: {
        label: (
          <div className={'block ' + color}>
            <Icon />
            <div>
              <small>{category}</small>
              <strong>{b.name}</strong>
            </div>
          </div>
        ),
      },
    }
  })
  const edges: Edge[] = links.map((l, i) => ({
    id: String(i),
    source: l.from,
    target: l.to,
    label: l.relation || 'связь',
  }))
  return { all, nodes, edges, source: data }
}
function Viewer() {
  const [graph, setGraph] = useState(() => load(sample as unknown as Scheme))
  const [current, setCurrent] = useState(0)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const active = graph.all[current]
  return (
    <main>
      <div className="bar">
        <Building2 />
        <b>СтройСвод</b>
        <span>BIS Web</span>
        <button
          title="Сохранить JSON"
          onClick={() =>
            download(
              new Blob([JSON.stringify(graph.source, null, 2)], { type: 'application/json' }),
              'Схема.json',
            )
          }
        >
          <Download />
          Сохранить
        </button>
        <button onClick={() => input.current?.click()}>
          <FolderOpen />
          Открыть JSON
        </button>
        <input
          ref={input}
          type="file"
          hidden
          accept=".json"
          onChange={async (e) => {
            const file = e.target.files?.[0]
            e.target.value = ''
            if (!file) return
            try {
              if (file.size > 500000) throw Error()
              setGraph(load(JSON.parse(await file.text())))
              setCurrent(0)
              setError('')
            } catch {
              setError('Проверьте файл схемы. Поддерживается JSON проекта до 500 КБ.')
            }
          }}
        />
      </div>
      <div className="context">
        <h1>{graph.all[0].name}</h1>
        <p>
          {error ||
            'Локальный просмотр схемы. Файлы остаются в браузере. Поручения, OCR и Word доступны в полной версии.'}
        </p>
      </div>
      <div className="board">
        <ReactFlow
          key={JSON.stringify(graph.source)}
          nodes={graph.nodes}
          edges={graph.edges}
          nodesDraggable={false}
          nodesConnectable={false}
          fitView
          onNodeClick={(_, n) => setCurrent(graph.all.findIndex((b) => b.id === n.id))}
          minZoom={0.05}
        >
          <Background gap={22} color="#becce0" />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
      <div className="info">
        <b>{active.name}</b>
        {graph.edges
          .filter((e) => e.source === active.id || e.target === active.id)
          .map((e) => {
            const idx = graph.all.findIndex((b) => b.id === (e.source === active.id ? e.target : e.source))
            return (
              <button key={e.id} onClick={() => setCurrent(idx)}>
                {e.label} · {graph.all[idx].name}
              </button>
            )
          })}
        <span>
          {graph.nodes.length} блоков · {graph.edges.length} связей
        </span>
      </div>
    </main>
  )
}
createRoot(document.getElementById('root')!).render(<Viewer />)
