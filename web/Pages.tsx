import { useState } from 'react'
import {
  CheckCircle2,
  ChevronRight,
  Clock3,
  Download,
  FileSpreadsheet,
  FileText,
  FileX2,
  FolderOpen,
  Mail,
  ScrollText,
  Search,
  Upload,
} from 'lucide-react'
import { fmt, useApp, type Doc, hasSharedSources, sharedOutputBlocked, readingIncomplete } from './model'
import { Composer } from './Graph'

export function Status({ status }: { status: Doc['status'] }) {
  const [Icon, text] = (
    {
      confirmed: [CheckCircle2, 'Проверен'],
      rejected: [FileX2, 'Отклонён'],
      review: [Clock3, 'На проверке'],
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
export function Documents() {
  const { p, page, open, state } = useApp()
  const [term, set] = useState('')
  const [block, setBlock] = useState('')
  const [status, setStatus] = useState(page === 'review' ? 'review' : '')
  const docs = p.docs.filter(
    (d) =>
      (!status || d.status === status) &&
      (!block || d.blocks.includes(block)) &&
      d.name.toLowerCase().includes(term.toLowerCase()),
  )
  return (
    <section className="page">
      <div className="content">
        {page === 'review' && (
          <p>
            Проверьте распознанные данные.{' '}
            {sharedOutputBlocked(state)
              ? 'Подтверждение сохранит источник; выдача черновиков заблокирована до проверки общих связей.'
              : 'После подтверждения проверьте использование источника в черновиках и спецификации.'}
          </p>
        )}
        <div className="filters">
          <label className="filter">
            <Search />
            <input placeholder="Название документа" value={term} onChange={(e) => set(e.target.value)} />
          </label>
          <select value={block} onChange={(e) => setBlock(e.target.value)}>
            <option value="">Все блоки</option>
            {p.blocks.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          {page !== 'review' && (
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">Все статусы</option>
              <option value="confirmed">Проверен</option>
              <option value="review">На проверке</option>
              <option value="rejected">Отклонён</option>
            </select>
          )}
        </div>
        <div className="surface">
          {docs.length ? (
            docs.map((d) => <DocRow key={d.id} d={d} wide />)
          ) : (
            <Empty text={page === 'review' ? 'Нет документов для проверки' : 'Документы не найдены'} />
          )}
        </div>
        <button className="btn import-btn" onClick={() => open({ type: 'upload' })}>
          <Upload />
          Загрузить документы
        </button>
      </div>
    </section>
  )
}
export function Orders() {
  const { p, open, state } = useApp()
  const blocked = sharedOutputBlocked(state)
  return (
    <section className="page">
      <div className="content">
        <h2>Новое поручение</h2>
        <Composer />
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
              const missing = Object.values(d.fields).filter((v) => !v).length
              return (
                <button key={d.id} className="docrow" onClick={() => open({ type: 'draft', id: d.id })}>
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
                  <ChevronRight className="end" />
                </button>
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
export function Specification() {
  const { p, open, file, state } = useApp()
  const hasShared = hasSharedSources(state)
  return (
    <section className="page">
      <div className="content">
        <div className="row wrap">
          <h2>Сводная ведомость</h2>
          <button
            className="btn primary"
            disabled={!p.spec.length || hasShared}
            onClick={() => file('/specification', 'Спецификация.xlsx')}
          >
            <Download />В Excel
          </button>
        </div>
        <p>
          Строки с одинаковым наименованием и единицей измерения суммируются по проверенным таблицам.
          Проверьте источники перед закупкой.
        </p>
        {hasShared && (
          <p className="notice">
            Ведомость показывает локальные документы. Выгрузка Excel с общими источниками пока отключена.
          </p>
        )}
        <div className="surface spec">
          {p.spec.length ? (
            <table>
              <thead>
                <tr>
                  <th>Наименование</th>
                  <th>Количество</th>
                  <th>Источники</th>
                </tr>
              </thead>
              <tbody>
                {p.spec.map((item, i) => (
                  <tr key={i}>
                    <td>{item.name}</td>
                    <td>
                      <b>{item.qty.replace('.', ',')}</b> {item.unit}
                    </td>
                    <td>
                      {item.sources.map((s, j) => (
                        <button
                          key={j}
                          className="source"
                          onClick={() => open({ type: 'document', id: s.doc, ref: s.ref })}
                        >
                          {s.name} · {s.ref} ({s.qty})
                        </button>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty text="Загрузите и подтвердите ведомость с колонками «Наименование», «Ед. изм.», «Количество»" />
          )}
        </div>
        <button className="btn import-btn" onClick={() => open({ type: 'upload' })}>
          <Upload />
          Добавить ведомость
        </button>
      </div>
    </section>
  )
}
