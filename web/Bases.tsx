import { useState } from 'react'
import { BookOpen, Building2, Layers, ArrowRight, LoaderCircle, AlertCircle, Upload, X } from 'lucide-react'
import { hasSharedSources, sharedOutputBlocked, useApp, fmt, count, readingIncomplete } from './model'
import { FileIcon, Status, Empty } from './Pages'
import { Modal } from './Panels'

const bases = [
  {
    key: 'knowledge',
    icon: BookOpen,
    name: 'База знаний',
  },
  {
    key: 'organization',
    icon: Building2,
    name: 'База организации',
  },
  {
    key: 'project',
    icon: Layers,
    name: 'База проекта',
  },
]
export function Setup() {
  const { state, save, busy, go } = useApp()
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
            go('bases')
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
        <button className="btn primary" disabled={busy}>
          Создать и подключить базы <ArrowRight />
        </button>
      </form>
    </Modal>
  )
}
export function Bases() {
  const { p, state, open, uploads, dismissFailedUpload, save, busy } = useApp()
  const [selected, select] = useState('project')
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('')
  const [blockFilter, setBlockFilter] = useState('')
  const [ownChoice, setOwnChoice] = useState('')
  const eligibleOwn = p.blocks.filter(b=>b.type==='organization' && state.roles.includes(b.kind))
  const shared = (state.sharedSources || []).filter(d => d.available)
  const items = p.docs.filter(d => d.scope === selected)
  const sharedItems = shared.filter(d => d.scope === selected)
  const kinds = [...new Set([...items,...sharedItems].map(d=>d.kind))].sort((a,b)=>(state.kinds[a]||a).localeCompare(state.kinds[b]||b,'ru'))
  const files = items.filter(d=>(!kind||d.kind===kind)&&(!status||d.status===status)&&(!blockFilter||d.blocks.includes(blockFilter)))
  const sharedFiles = sharedItems.filter(d=>(!kind||d.kind===kind)&&(!status||status==='confirmed')&&(!blockFilter||d.blocks.includes(blockFilter)))
  const activeJobs = uploads.filter(j=>j.project===p.id && (j.status==='queued'||j.status==='processing'))
  const loading = (scope:string) => activeJobs.some(j=>j.scope === scope)
  const visibleJobs = activeJobs.filter(j=>j.scope===selected || !j.scope)
  const errors = uploads.filter(j=>j.project===p.id && j.status==='failed' && (j.scope||'project')===selected)
  const blockFor = (scope:string) => p.blocks.find(b=>scope==='knowledge'?b.type==='knowledge':scope==='organization'?b.id===(p.own||'company'):b.type==='object')?.id||p.blocks[0].id
  const choose = (key:string) => { if(key!==selected){select(key);setKind('');setStatus('');setBlockFilter('')} }
  const upload = (key:string) => {choose(key);open({type:'upload',id:blockFor(key),scope:key})}
  const current=bases.find(b=>b.key===selected)!
  return <section className="page bases-page" aria-label="Три базы">
    <div className="content bases-workspace">
      <div className="base-tabs">
        {bases.map(({key,icon:Icon,name})=>{
          const local=p.docs.filter(d=>d.scope===key), common=shared.filter(d=>d.scope===key)
          return <section className={'base-card '+(selected===key?'active':'')} key={key}>
            <button className="base-info" aria-pressed={selected===key} onClick={()=>choose(key)}>
              <Icon size={20}/><div><b>{name}</b><small>{count(local.length+common.length)}</small></div>
              {loading(key)&&<LoaderCircle className="spin base-upload-light" data-testid={'base-loading-'+key} size={16} aria-label="Идёт загрузка"/>}
            </button>
            <button className="icon base-upload-button" title={'Загрузить · '+name} aria-label={'Загрузить · '+name} onClick={()=>upload(key)}><Upload size={19}/></button>
          </section>
        })}
      </div>
      {state.sharedSources?.some(d=>!d.available) ? <p className="notice issue" role="alert">Недоступны общие источники. Поиск и выдача заблокированы.</p>
       : hasSharedSources(state)&&sharedOutputBlocked(state) ? <p className="notice" role="status">Выдача черновиков с общими источниками заблокирована.</p> : null}
      <div className="register-head">
        <div><h2>{current.name}</h2><small>{files.length+sharedFiles.length} из {items.length+sharedItems.length}</small></div>
        {activeJobs.some(j=>!j.scope)&&<LoaderCircle className="spin base-upload-light" size={18} aria-label="Распознавание базы документов"/>}
      </div>
      {selected==='organization' && !p.own && eligibleOwn.length>0 && !p.sample && <div className="register-filters">
        <select aria-label="Моя организация" value={eligibleOwn.some(b=>b.id===ownChoice)?ownChoice:''} onChange={e=>setOwnChoice(e.target.value)}>
          <option value="">Выберите свою организацию</option>
          {eligibleOwn.map(b=><option key={b.id} value={b.id}>{b.name} · {b.kind}</option>)}
        </select>
        <button className="btn primary" disabled={busy||!eligibleOwn.some(b=>b.id===ownChoice)} onClick={()=>save('/own-organization/'+encodeURIComponent(ownChoice),{})}>Подтвердить организацию</button>
      </div>}
      <div className="register-filters">
        <select aria-label="Вид документа" value={kind} onChange={e=>setKind(e.target.value)}><option value="">Все виды</option>{kinds.map(k=><option value={k} key={k}>{state.kinds[k]||k}</option>)}</select>
        <select aria-label="Статус документа" value={status} onChange={e=>setStatus(e.target.value)}><option value="">Все статусы</option><option value="confirmed">Проверен</option><option value="review">Не проверен</option><option value="rejected">Отклонён</option></select>
        {selected==='project'&&<select aria-label="Блок проекта" value={blockFilter} onChange={e=>setBlockFilter(e.target.value)}><option value="">Все блоки</option>{p.blocks.map(b=><option key={b.id} value={b.id}>{b.name}</option>)}</select>}
      </div>
      {errors.map(job=><div className="base-load-error" key={job.id} role="alert"><AlertCircle size={16}/><span>{job.name} · {job.error||'Ошибка загрузки'}</span><button className="icon" aria-label="Скрыть ошибку загрузки" onClick={()=>dismissFailedUpload(job.id)}><X size={16}/></button></div>)}
      {visibleJobs.length>0&&<div className="base-upload-jobs" aria-label="Загрузка документов">
        {visibleJobs.map(job=>{
          const sending=job.phase==='sending'
          const knownPages=job.phase==='reading' && !!job.total
          const percent=sending ? job.transferred ?? 0 : knownPages ? Math.floor(Math.min(1,(job.processed||0)/job.total!)*100) : undefined
          const label=job.status==='queued' ? 'В очереди' : sending ? 'Загрузка файла' :
            knownPages ? 'Чтение: '+(job.processed||0)+' из '+job.total+' стр.' : 'Файл передан · распознавание и сохранение'
          return <div className="base-upload-job" key={job.id} data-testid="upload-job">
            <FileIcon name={job.name}/><div className="upload-job-detail"><b>{job.name}</b>
              <div className="upload-job-label"><span>{label}</span>{percent!==undefined&&<strong>{percent}%</strong>}</div>
              {percent!==undefined ? <progress value={percent} max={100} aria-label={label+' · '+job.name}/> :
                job.status==='processing' ? <progress aria-label={label+' · '+job.name}/> : null}
            </div>
          </div>
        })}
      </div>}
      <div className="surface base-register">
        <div className="register-table-head" aria-hidden="true"><span>Документ</span><span>Вид</span><span>Добавлен</span><span>Статус</span></div>
        {!files.length&&!sharedFiles.length&&!visibleJobs.length&&<Empty text={items.length+sharedItems.length?'Документы не найдены':'Нет документов'}/>}
        {files.map(d=><button key={d.id} className="base-file register-row" onClick={()=>open({type:'document',id:d.id})}>
          <span className="register-name"><FileIcon name={d.name}/><span><b>{d.name}</b><small>{Math.max(1,Math.round(d.size/1024))} КБ · v{d.version}{readingIncomplete(d)&&' · Не полностью прочитан'}</small></span></span>
          <span className="register-kind">{state.kinds[d.kind]||d.kind}</span><span className="register-date">{fmt(d.added)}</span><Status status={d.status}/>
        </button>)}
        {sharedFiles.map(d=><button className="base-file register-row" key={d.id} onClick={()=>open({type:'document',id:d.id})}>
          <span className="register-name"><FileIcon name={d.name}/><span><b>{d.name}</b><small>Общий источник · только чтение</small></span></span>
          <span className="register-kind">{state.kinds[d.kind]||d.kind}</span><span className="register-date">—</span><Status status="confirmed"/>
        </button>)}
      </div>
    </div>
  </section>
}
