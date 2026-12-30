import {
  CheckCircle2,
  ChevronRight,
  Clock3,
  FileSpreadsheet,
  FileText,
  FileX2,
  FolderOpen,
  Mail,
  ScrollText,
  Download,
  Settings2,
} from 'lucide-react'
import { fmt, useApp, type Doc, sharedOutputBlocked, readingIncomplete } from './model'
import { Composer } from './Graph'
import { DraftFormChoices } from './Chat'

export function Status({ status }: { status: Doc['status'] }) {
  const [Icon, text] = (
    {
      confirmed: [CheckCircle2, 'Проверен'],
      rejected: [FileX2, 'Отклонён'],
      review: [Clock3, 'Не проверен'],
    } as const
  )[status]
  return (
    <span className={'status ' + status}>
      <Icon />
      {text}
    </span>
  )
}
export function FileIcon({ name }: { name: string }) {
  const ext = name.split('.').at(-1)?.toLowerCase()
  const sheet = ['xlsx', 'csv'].includes(ext || '')
  return (
    <span className={'badge ' + (sheet ? 'green' : ext === 'pdf' ? 'rose' : 'blue')}>
      {sheet ? <FileSpreadsheet /> : <FileText />}
    </span>
  )
}
export function DocRow({ d, wide = false }: { d: Doc; wide?: boolean }) {
  const { open, p } = useApp()
  return (
    <button className="docrow" onClick={() => open({ type: 'document', id: d.id })}>
      <FileIcon name={d.name} />
      <div className="grow">
        <b>{d.name}</b>
        <small>
          {Math.max(1, Math.round(d.size / 1024))} КБ · Версия {d.version} {d.ocr && '· OCR'} {readingIncomplete(d) && '· Не полностью прочитан'}
        </small>
      </div>
      {wide && (
        <>
          <span className="links">
            {p.blocks
              .filter((b) => d.blocks.includes(b.id))
              .map((b) => b.name)
              .join(', ')}
          </span>
          <span className="date">{fmt(d.added)}</span>
        </>
      )}
      <Status status={d.status} />
      <ChevronRight className="end" />
    </button>
  )
}
export function Empty({ text }: { text: string }) {
  return (
    <div className="empty">
      <FolderOpen />
      {text}
    </div>
  )
}
export function Orders() {
  const { p, open, state, file } = useApp()
  const blocked = sharedOutputBlocked(state)
  return (
    <section className="page orders-page">
      <div className="content">
        <Composer full />
        {p.journey?.length ? (
          <details className="task-log">
            <summary>История поручений · {p.journey.length}</summary>
            {[...p.journey].reverse().map((j, i) => (
              <div key={i}>
                <span>{j.query}</span>
                <small>
                  {j.method} · {j.ms} мс
                </small>
              </div>
            ))}
          </details>
        ) : null}
        <h2>Черновики</h2>
        <div className="surface">
          {p.drafts.length ? (
            p.drafts.map((d) => {
              const missing = d.blankFields?.length ?? Object.values(d.fields).filter((v) => !v).length
              const ready=!!d.artifact.sha256&&!blocked
              return (
                <div key={d.id} className="order-register-item"><div className="docrow" data-draft-id={d.id}>
                  <span className="badge blue">{(d.type === 'letter' || d.type === 'correspondence') ? <Mail /> : <ScrollText />}</span>
                  <div className="grow">
                    <b>{d.title}</b>
                    <small>
                      {p.activeTask === d.id ? 'В работе · ' : ''}
                      {d.query}
                    </small>
                  </div>
                  <span className="date">{fmt(d.created)}</span>
                  <span className={'status ' + (blocked || missing ? 'review' : 'confirmed')}>
                    {blocked
                      ? 'Выдача заблокирована'
                      : d.stage === 'paused'
                        ? 'Пауза'
                        : d.stage === 'failed'
                          ? 'Ошибка сборки'
                          : d.blocked
                            ? 'Уточнить выбор'
                            : missing
                              ? 'Пропуски · ' + missing
                              : d.artifact.sha256
                                ? 'Word проверен'
                                : 'Проверить'}
                  </span>
                  {ready && <button className="btn primary" onClick={()=>file('/orders/'+d.id+'/word?sha='+encodeURIComponent(d.artifact.sha256||''),d.title+'.docx')}><Download size={15}/> Скачать Word</button>}
                  <button className="icon" title="Расширенная настройка черновика" aria-label="Настроить черновик" onClick={()=>open({type:'draft',id:d.id})}><Settings2 size={17}/></button>
                </div>{!ready&&<div className="order-inline-choice"><DraftFormChoices draft={d}/></div>}</div>
              )
            })
          ) : (
            <Empty text="Здесь будут храниться подготовленные письма и акты" />
          )}
        </div>
      </div>
    </section>
  )
}
