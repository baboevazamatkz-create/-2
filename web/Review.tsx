import { useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, Download, Link2, Plus, Trash2, X } from 'lucide-react'
import { FollowUp, DraftStatus, SourceSetup } from './Workflow'
import { Modal } from './Panels'
import { Status } from './Pages'
import { VisualTables } from './VisualTables'
import { draftProvenanceNotice } from './draftProvenance'
import { request, useApp, type Detail, type Fact, type Order, sharedOutputBlocked, readingIncomplete } from './model'

function Scan({ doc, active }: { doc: Detail; active: string }) {
  const { base } = useApp()
  const [url, setUrl] = useState('')
  const [enlarge, setEnlarge] = useState(false)
  const number = active.match(/^Стр\. (\d+)/)?.[1] || '1'
  useEffect(() => {
    let visible = true,
      source = ''
    setUrl('')
    request(base + '/docs/' + doc.id + '/scan/' + number, 'GET', undefined, true)
      .then((blob) => {
        if (visible) {
          source = URL.createObjectURL(blob)
          setUrl(source)
        }
      })
      .catch(() => {
        if (visible) setUrl('error')
      })
    return () => {
      visible = false
      if (source) URL.revokeObjectURL(source)
    }
  }, [doc.id, number])
  if (url === 'error') return <p>Для сверки скачайте оригинал.</p>
  if (!url) return <small>Подготовка страницы…</small>
  return (
    <button
      title="Изменить масштаб страницы"
      className={'scan-image ' + (enlarge ? 'magnified' : '')}
      onClick={() => setEnlarge(!enlarge)}
    >
      <img src={url} alt={'Оригинал, страница ' + number} />
    </button>
  )
}
export function Review({ id, focus: citation, field, editDocument }: { id: string; focus?: string; field?: string; editDocument?: boolean }) {
  // Citation labels describe provenance; the document viewer uses the unmodified row location.
  const focus = citation?.replace(/ · ручное уточнение \(не цитата\)$/, '')
  const { base, p, save, file, state, close, tell, busy, open } = useApp()
  const [doc, setDoc] = useState<Detail>()
  const [editing, setEditing] = useState(Boolean(field || editDocument))
  const [settings, change] = useState<{
    kind: string
    scope: string
    mapping: Record<string, string>
    replaces?: string
  }>({ kind: 'other', scope: 'project', mapping: {} })
  const [facts, set] = useState<Fact[]>([])
  const [active, select] = useState(focus || '')
  const [links, setLinks] = useState<string[]>([])
  const [error, setError] = useState('')
  const [expanded, expand] = useState(false)
  const [automatic, setAutomatic] = useState(true)
  const nativeDoc = p.docs.find((d) => d.id === id)
  const nativeRevision = nativeDoc?.revision
  type ReadingJob = {
    id: string; state: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
    revision: string; processed: number; total?: number; error?: string; result_revision?: string
  }
  const [reading, setReading] = useState<ReadingJob | null>(null)
  const [readingBusy, setReadingBusy] = useState(false)
  const [readingHistory, setReadingHistory] = useState<{revision:string;archived:string;status:string;warningCount:number;factCount:number}[]>([])
  const lastReading = useRef('')
  const jobActive = reading?.state === 'queued' || reading?.state === 'running'
  const waitingRefresh = reading?.state === 'completed' && nativeDoc?.previousReading !== reading.revision
  const readingLocked = readingBusy || jobActive || waitingRefresh
  useEffect(() => {
    // A backend task keeps running after this document/modal is closed.
    let alive = true
    setReading(null)
    setReadingHistory([])
    lastReading.current = ''
    if (!nativeRevision) return
    const query = () => {
      void request(base+'/docs/'+id+'/reread').then((job: ReadingJob | null) => {
        if (!alive) return
        setReading(job)
        if (job?.state === 'completed' && nativeDoc?.previousReading !== job.revision && lastReading.current !== job.id) {
          lastReading.current = job.id
          void save('@/workspace', undefined, 'GET')
        }
      }).catch(() => {})
    }
    query()
    void request(base+'/docs/'+id+'/reading-history').then(rows => { if (alive) setReadingHistory(rows) }).catch(() => {})
    const timer = window.setInterval(query, 2500)
    return () => { alive = false; window.clearInterval(timer) }
  }, [base,id,nativeRevision])

  const canBuild = facts.some(
    (f) =>
      f.state !== 'rejected' &&
      [
        'Объект',
        'Заказчик',
        'Генподрядчик',
        'Подрядчик',
        'Субподрядчик',
        'Поставщик',
        'Проектировщик',
        'Застройщик',
      ].includes(f.key),
  )
  useEffect(() => {
    let current = true
    setError('')
    setDoc(undefined)
    request(base + '/docs/' + id)
      .then((d: Detail) => {
        if (!current) return
        setDoc(d)
        change({
          kind: d.kind,
          scope: d.scope,
          mapping: Object.fromEntries((d.slots || []).map((s) => [s.id, s.key])),
          replaces: d.replaces,
        })
        set(d.facts)
        setLinks(d.blocks)
      })
      .catch((e: Error) => {
        if (current) setError(e.message)
      })
    return () => {
      current = false
    }
  }, [id, base, nativeRevision])
  useEffect(() => {
    if (active) document.querySelector('.original .marked')?.scrollIntoView({ block: 'center' })
  }, [active, doc])
  useEffect(() => {
    if (field && doc) document.querySelector<HTMLInputElement>('.field[data-requested] input')?.focus()
  }, [field, doc])
  if (!doc)
    return (
      <Modal title="Документ">
        <div className="pad">{error || 'Загрузка…'}</div>
      </Modal>
    )
  const profileEligible =
    doc.status === 'confirmed' &&
    doc.kind === 'custom_form' &&
    /\.docx$/i.test(doc.name) &&
    Boolean(doc.slots?.length)
  const profileCurrent = Boolean(
    doc.formProfile && doc.formProfile.revision === doc.revision && doc.formProfile.digest === doc.digest,
  )
  const dirty =
    settings.kind !== doc.kind ||
    settings.scope !== doc.scope ||
    settings.replaces !== doc.replaces ||
    (doc.slots || []).some((slot) => (settings.mapping[slot.id] || '') !== slot.key) ||
    JSON.stringify(facts) !== JSON.stringify(doc.facts) ||
    [...links].sort().join('|') !== [...doc.blocks].sort().join('|')
  const refs = new Set([id, settings.replaces].filter(Boolean))
  const impact = p.drafts
    .map((d) => ({
      d,
      affected: [
        ...Object.entries(d.fields)
          .filter(([, v]) => v && refs.has(v.doc))
          .map(([key]) => key),
        ...(refs.has(d.activeTemplate) ? ['Бланк'] : []),
        ...(d.requirements.some((r) => refs.has(r.doc)) ? ['Требования'] : []),
      ],
    }))
    .filter((o) => o.affected.length)
  const requested = (f: Fact) =>
    Boolean(field && f.ref === focus && (field === f.key || (field === 'Подписант' && f.key === 'ФИО')))
  const update = (i: number, patch: Partial<Fact>) =>
    set((old) => old.map((f, j) => (j === i ? { ...f, ...patch } : f)))
  const startReading = async () => {
    if (!doc || dirty || readingBusy || jobActive) return
    if (!window.confirm('Повторное чтение сохранит оригинал и историю. Если появится новая редакция, прежние подтверждения данных и ссылки на старую редакцию будут отозваны. Продолжить?')) return
    setReadingBusy(true)
    try {
      const next = await request(base+'/docs/'+id+'/reread','POST',{revision:doc.revision})
      setReading(next)
      tell('Повторное чтение начато. Можно продолжать работу в других разделах.')
    } catch (e) { tell((e as Error).message) }
    finally { setReadingBusy(false) }
  }
  const cancelReading = async () => {
    if (!reading || !jobActive) return
    try {
      const next: ReadingJob = await request(base+'/docs/'+id+'/reread/'+reading.id,'DELETE')
      setReading(next)
      if (next.state === 'cancelled') tell('Повторное чтение отменено. Прежняя редакция сохранена.')
      else if (next.state === 'completed') tell('Чтение уже завершилось до отмены.')
    } catch (e) { tell((e as Error).message) }
  }
  const commit = async (status: string) => {
    if (readingLocked) return tell('Дождитесь окончания чтения или отмените его.')
    if (links.length === 0) return tell('Выберите блок для документа')
    const confirm = facts.map(({ key, value, state, ref }) => ({
      key,
      value,
      state: state === 'rejected' ? state : 'confirmed',
      ref,
    }))
    if (status === 'confirmed' && confirm.some((f) => f.state !== 'rejected' && !f.value.trim()))
      return tell('Заполните или отклоните пустое поле')
    const result = await save('/docs/' + id + '/review', {
      ...settings,
      status,
      version: doc.revision,
      facts: confirm,
      blocks: links,
      build_graph: automatic && canBuild,
    })
    if (result) {
      const added = result.project.blocks.length - p.blocks.length
      close()
      tell(
        added
          ? 'Данные подтверждены. Добавлено блоков: ' + added
          : status === 'confirmed'
            ? sharedOutputBlocked(result)
              ? 'Данные подтверждены. Выдача черновиков заблокирована.'
              : 'Данные подтверждены. Проверьте состояние черновиков.'
            : 'Документ исключён из заполнения',
      )
    }
  }
  return (
    <Modal title={doc.name} wide>
      <div className="strip">
        <Status status={doc.status} />
        <span>Версия {doc.version}</span>
        {doc.ocr && <b className="orange">Скан · OCR</b>}
        <button className="source" onClick={() => file('/docs/' + id + '/file', doc.name)}>
          <Download />
          Оригинал
        </button>
        {!editing && nativeRevision && <button className="btn" disabled={busy || readingLocked} onClick={()=>setEditing(true)}>Уточнить данные</button>}
        {nativeRevision && (
          <button className="btn" disabled={busy || dirty || readingLocked}
            title={dirty ? 'Сначала сохраните или отмените изменения' : 'Перечитать оригинал новым способом'}
            onClick={startReading}>Перечитать документ</button>
        )}
        {jobActive && <button className="btn" onClick={cancelReading}>Отменить чтение</button>}
        {profileEligible && (
          <button
            className="btn"
            disabled={busy || dirty || readingLocked}
            title={dirty ? 'Сначала сохраните карту и данные формы' : 'Подтвердить назначение полей бланка'}
            onClick={() => open({ type: 'form-profile', id })}
          >
            {profileCurrent
              ? 'Профиль подтверждён · открыть'
              : doc.formProfile
                ? 'Профиль устарел · обновить'
                : 'Настроить профиль формы'}
          </button>
        )}
      </div>
      {reading && (
        <div className="notice">
          {jobActive ? (reading.total ? `Повторное чтение: ${reading.processed} из ${reading.total} страниц (запланировано к проверке). ` : 'Повторное чтение в очереди или выполняется. ') + 'Можно закрыть это окно; прежняя редакция действует до успешного завершения.'
            : reading.state === 'completed' ? 'Повторное чтение завершено. ' + (reading.total ? `Проверено ${reading.processed} из ${reading.total} запланированных страниц. ` : '') + 'Новые выдержки доступны; прежние подтверждения не перенесены.'
            : reading.state === 'cancelled' ? 'Повторное чтение отменено. Прежняя редакция сохранена.'
            : (reading.error || 'Повторное чтение не завершено. Прежняя редакция сохранена.') + (reading.total ? ` Проверено ${reading.processed} из ${reading.total} запланированных страниц.` : '')}
        </div>
      )}
      {nativeRevision && readingHistory.length > 0 && (
        <details className="notice">
          <summary>История чтения ({readingHistory.length})</summary>
          {readingHistory.map(h => <div key={h.revision}>
            {new Date(h.archived).toLocaleString('ru')} · полей {h.factCount} · предупреждений {h.warningCount}
            <button className="source" onClick={() => void file('/docs/'+id+'/reading-history/'+h.revision,'История чтения '+h.revision+'.json')}>Скачать архив</button>
          </div>)}
          <small>Архив не участвует в поиске и формировании документов.</small>
        </details>
      )}
      {profileEligible && dirty && (
        <div className="notice">
          Сначала подтвердите изменения карты и данных. Профиль использует только сохранённую редакцию.
        </div>
      )}
      {!editing && (readingIncomplete(doc) || doc.ocr || doc.warnings.length>0) && (
        <details className="notice" open={readingIncomplete(doc)}>
          <summary>{readingIncomplete(doc) ? 'Документ прочитан не полностью' : 'Сведения о распознавании'}</summary>
          {readingIncomplete(doc) && <p>Часть текста может отсутствовать. Оригинал доступен, чтение можно повторить.</p>}
          {doc.ocr && <p>Текст распознан с изображения; возможны ошибки OCR.</p>}
          {doc.warnings.map(s=><p key={s}>{s}</p>)}
        </details>
      )}
      {!editing && doc.status==='review' && <div className="notice">Автоматически распознанный текст. Сведения не проверены; их можно уточнить при необходимости.</div>}
      <div className={'split '+(!editing?'source-only':'')}>
        <div className="original">
          <h3>Текст источника</h3>
          {/\.(png|jpe?g|pdf)$/i.test(doc.name) && <Scan doc={doc} active={active} />}
          {nativeRevision && /\.pdf$/i.test(doc.name) && <VisualTables doc={doc} active={active} />}
          {doc.lines.map((l, i) => (
            <button
              key={i}
              onClick={() => select(l.ref)}
              className={
                active === l.ref
                  ? 'marked'
                  : doc.uncertain?.includes(l.ref)
                    ? 'uncertain'
                    : facts.some((f) => f.ref === l.ref)
                      ? 'highlight'
                      : ''
              }
            >
              <small>
                {l.ref}
                {doc.uncertain?.includes(l.ref) && ' · Низкая уверенность OCR'}
              </small>
              {l.cells?.length ? <span className="extracted-row" aria-label="Ячейки таблицы">{l.cells.map(c=><span key={c.ref} style={{flexGrow:c.span,flexBasis:0}} title={c.ref}>{c.text || (c.anchor !== c.ref ? '↳ объединено' : '—')}</span>)}</span> : l.text}
              {!!l.context?.length && <small className="extracted-context">Связанный контекст: {l.context.map(c=>c.text).join(' · ')}</small>}
            </button>
          ))}
          {settings.kind === 'letter_form' && (doc.slots || []).filter(s => s.plainBody).map(s => (
            <button type="button" key={s.id} className={active === s.ref ? 'marked' : ''} onClick={() => select(s.ref)}>
              <small>{s.ref} · место заполнения, не извлечённый текст</small>
              Пустой абзац
            </button>
          ))}
          {doc.lines.length === 0 && <p>Извлечённого текста нет.</p>}
        </div>
        {editing && <div className="review-fields stack" inert={readingLocked}>
          {field && (
            <div className="notice">
              Сверьте поле «{field}» с оригиналом. Исправление изменит источник для связанных поручений.
              {field === 'Дата работ' && !facts.some(requested) && (
                <button
                  className="source"
                  onClick={() =>
                    set([
                      ...facts,
                      { key: field, ref: focus || 'Вручную', value: '', raw: '', state: 'pending' },
                    ])
                  }
                >
                  Добавить дату по выбранной записи
                </button>
              )}
            </div>
          )}
          {impact.length > 0 && (
            <details className="map-panel">
              <summary>Зависимые черновики · {impact.length}</summary>
              {impact.map(({ d, affected }) => (
                <p key={d.id}>
                  <b>{d.title}</b> · {affected.join(', ')}
                </p>
              ))}
              <p>При изменении оснований прежняя выгрузка будет закрыта до новой проверки.</p>
            </details>
          )}
          <button className="link-toggle" onClick={() => expand(!expanded)}>
            <Link2 />
            Связанные блоки · {links.length}
            <ChevronDown />
          </button>
          {expanded && (
            <div className="stack">
              {p.blocks.map((b) => (
                <label className="tick" key={b.id}>
                  <input
                    type="checkbox"
                    checked={links.includes(b.id)}
                    onChange={() =>
                      setLinks(links.includes(b.id) ? links.filter((l) => l !== b.id) : [...links, b.id])
                    }
                  />
                  {b.name}
                </label>
              ))}
              <button
                className="btn"
                disabled={!links.length || busy}
                onClick={async () => {
                  if (await save('/docs/' + id + '/blocks', { blocks: links })) {
                    tell('Связи обновлены')
                    expand(false)
                  }
                }}
              >
                Сохранить связи
              </button>
            </div>
          )}
          {canBuild && !settings.kind.endsWith('_form') && settings.kind !== 'archive' && (
            <label className="tick auto">
              <input type="checkbox" checked={automatic} onChange={() => setAutomatic(!automatic)} />
              Связать организации и объекты по реквизитам, создать недостающие блоки
            </label>
          )}
          <SourceSetup doc={doc} settings={settings} change={change} focus={select} />
          <h3>Проверка данных</h3>
          <small>
            Извлечено строк: {doc.lines.filter((line) => line.text.trim()).length} ·
            найдено полей: {doc.facts.length} · позиций: {doc.items.length}
          </small>
          {readingIncomplete(doc) && (
            <div className="notice issue" role="alert">
              Документ прочитан не полностью. Сверьте указанные ниже страницы с оригиналом;
              при необходимости разделите файл или добавьте недостающие поля. Подтверждение
              найденных данных не означает полного чтения документа.
            </div>
          )}
          {doc.ocr && (
            <div className="notice">
              Текст распознан с изображения. Сверьте значения с оригиналом. Строки с низкой уверенностью
              отмечены отдельно.
            </div>
          )}
          {doc.warnings.map((s) => (
            <div className="notice" key={s}>
              {s}
            </div>
          ))}
          {doc.items.length > 0 && (
            <div>
              <b>Позиций для спецификации · {doc.items.length}</b>
              {doc.items.map((item, i) => (
                <button key={i} className="line-item" onClick={() => select(item.ref)}>
                  {item.name}
                  <b>
                    {item.qty} {item.unit}
                  </b>
                </button>
              ))}
            </div>
          )}
          {!facts.length && !doc.items.length ? (
            <p>
              Реквизиты не найдены. Можно подтвердить текст для поиска или выделить строку слева и добавить
              поле.
            </p>
          ) : (
            facts.length > 0 && (
              <p>Сверьте важные поля. Исправьте значения или исключите их крестиком перед подтверждением.</p>
            )
          )}
          {facts.map((f, i) => (
            <div
              key={i}
              data-requested={requested(f) || undefined}
              className={'field ' + (f.state === 'rejected' ? 'off' : '')}
              onFocus={() => select(f.ref)}
            >
              <div className="row">
                <select
                  aria-label="Тип поля"
                  value={f.key}
                  onChange={(e) => update(i, { key: e.target.value })}
                >
                  {state.keys.map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
                <button className="source" onClick={() => select(f.ref)}>
                  {f.ref}
                </button>
              </div>
              <div className="row">
                <input
                  aria-label={f.key}
                  maxLength={500}
                  value={f.value}
                  disabled={f.state === 'rejected'}
                  onChange={(e) => update(i, { value: e.target.value })}
                />
                <button
                  className="icon"
                  title={f.state === 'rejected' ? 'Восстановить' : 'Отклонить поле'}
                  onClick={() => update(i, { state: f.state === 'rejected' ? 'pending' : 'rejected' })}
                >
                  {f.state === 'rejected' ? <Check /> : <X />}
                </button>
              </div>
              {f.raw && f.raw !== f.value && <small>Было: {f.raw}</small>}
            </div>
          ))}
          <button
            className="btn"
            onClick={() =>
              set([
                ...facts,
                {
                  key: state.keys[0],
                  value: doc.lines.find((l) => l.ref === active)?.text.slice(0, 500) || '',
                  ref: active || 'Вручную',
                  raw: '',
                  state: 'pending',
                },
              ])
            }
          >
            <Plus />
            Добавить поле
          </button>
        </div>}
      </div>
      {editing && <div className="footer">
        <button className="btn danger" disabled={busy || readingLocked} onClick={() => commit('rejected')}>
          Отклонить
        </button>
        <button className="btn primary" disabled={busy || readingLocked} onClick={() => commit('confirmed')}>
          <Check />
          Подтвердить данные
        </button>
      </div>}
    </Modal>
  )
}

export function DraftView({ id }: { id: string }) {
  const { p, save, open, file, close, busy, command, state } = useApp()
  const d = p.drafts.find((item) => item.id === id)
  const [remove, setRemove] = useState(false)
  const [correspondenceText, setCorrespondenceText] = useState(d?.correspondenceText || '')
  const [wording, setWording] = useState<{text:string;method:string;topic:string}>()
  const [wordingError, setWordingError] = useState('')
  const [suggesting, setSuggesting] = useState(false)
  const wordingEpoch = useRef(0)
  const formRevision = d?.templates.find(t=>t.id===d.activeTemplate)?.revision
  useEffect(() => {
    wordingEpoch.current++;setWording(undefined);setWordingError('');setSuggesting(false)
    return () => { wordingEpoch.current++ }
  },[id,p.id,p.version,d?.activeTemplate,formRevision,state.localPlannerEnabled])

  useEffect(() => { setCorrespondenceText(d?.correspondenceText || '') }, [id, d?.correspondenceText])
  if (!d) return null
  if (sharedOutputBlocked(state))
    return (
      <Modal title={d.title}>
        <div className="pad stack">
          <p role="alert" className="notice issue">
            Создание, просмотр и выдача черновика заблокированы до проверки общих источников.
          </p>
          <button className="btn" onClick={() => open({ type: 'shared-library' })}>
            Общая библиотека
          </button>
        </div>
      </Modal>
    )
  const { type, query, template, record, block, selections, organization, partial, authority } = d
  const update = (patch: Partial<Order>) =>
    save('/orders?key=' + id + '&version=' + p.version, {
      type,
      query,
      template,
      record,
      block,
      selections,
      organization,
      partial,
      authority,
      ...(type === 'correspondence' ? { correspondenceText: d.correspondenceText || '', templateRevision: d.templateRevision || '' } : {}),
      ...patch,
    })
  const preference = (target: 'template' | 'authority', enabled: boolean) =>
    save('/orders/' + id + '/preference', { version: p.version, target, enabled })
  const companies = p.blocks.filter((b) => b.type === 'organization' && b.kind === 'Генподрядчик')
  const sites = p.blocks.filter((b) => ['object', 'part', 'section'].includes(b.type))
  const entries = Object.entries(d.fields)
  const missing = entries.filter(([, v]) => !v).length
  const preliminary = new Set([...Object.keys(d.mappedPlan?.slots || {}), ...Object.keys(d.mappedParticipants?.slots || {}), ...Object.keys(d.mappedProvisionalSuggestions || {}).filter(k=>d.mappedProvisionalSuggestions?.[k]?.inCell)]).size
  const dirtyBody = type === 'correspondence' && correspondenceText !== (d.correspondenceText || '')
  const canSuggest = type === 'correspondence' && state.localPlannerAvailable && state.localPlannerEnabled
    && formRevision && d.activeTemplate && (!d.templateRevision || d.templateRevision===formRevision)
    && d.stage!=='paused' && !dirtyBody && !busy && !suggesting
  async function suggestWording(){
    if(!d || !canSuggest || !formRevision)return
    const now=++wordingEpoch.current
    setSuggesting(true);setWording(undefined);setWordingError('')
    try{
      const result=await request('/p/'+encodeURIComponent(p.id)+'/orders/'+encodeURIComponent(id)+'/correspondence-suggestion','POST',{
        version:p.version,template:d.activeTemplate,revision:formRevision,
      })
      if(now!==wordingEpoch.current)return
      if(result.version!==p.version||result.template!==d.activeTemplate||result.revision!==formRevision)throw new Error('Редакция изменилась. Запросите формулировку заново.')
      if(result.suggestion)setWording(result.suggestion)
      else setWordingError('Нет однозначной безопасной формулировки. Введите текст самостоятельно.')
    }catch(err){if(now===wordingEpoch.current)setWordingError((err as Error).message)}
    finally{if(now===wordingEpoch.current)setSuggesting(false)}
  }
  return (
    <Modal title={d.title} wide>
      <div className="strip">
        <span className="status review">{d.stage === 'paused' ? 'Приостановлено' : 'Черновик'}</span>
        <span>
          Подтверждено · {entries.length - missing} из {entries.length}{preliminary > 0 && ' · Предварительно внесено: ' + preliminary}
        </span>
        <button
          className="source"
          disabled={busy}
          onClick={() => command(d.stage === 'paused' ? 'Возобнови поручение' : 'Приостанови поручение', id, undefined, undefined, true)}
        >
          {d.stage === 'paused' ? 'Возобновить' : 'Пауза'}
        </button>
      </div>
      <div className="split">
        <div className="paper">
          {d.body.split(/(⟦[^⟧]+⟧)/g).map((text, i) => (i % 2 ? <mark key={i}>{text}</mark> : text))}
        </div>
        <div className="review-fields stack">
          <DraftStatus draft={d} unsaved={dirtyBody} />
          {d.stage === 'paused' && (
            <p className="notice">
              Сборка и скачивание приостановлены. После возобновления основания будут сверены заново.
            </p>
          )}
          {type === 'correspondence' && <div className="stack map-panel">
            <b>Бланк: {d.templates.find(t => t.id === d.activeTemplate)?.name || 'не выбран'}</b>
            {d.autoDraft && <p role="status" className="notice">{draftProvenanceNotice(d.autoDraft)} Проверьте содержание и пропуски. Подписание и отправка не выполнялись.
            </p>}
            {!!d.autoDraft?.omittedTerms?.length && <p role="status" className="notice issue">Проверьте полноту поручения: в текст могли не войти {d.autoDraft.omittedTerms.join(', ')}.</p>}
            {!!d.autoDraft?.sources.length && <div className="stack"><small>Выдержки для сверки:</small>
              {d.autoDraft.sources.map(source => <button className="source" key={source.doc + source.location}
                onClick={()=>open({type:'document',id:source.doc,ref:source.location})}>{source.name} · {source.location}</button>)}
            </div>}
            {d.autoDraftInvalid && <div className="stack"><p role="alert" className="notice issue">Основания изменились. Устаревший текст скрыт; очистите его и повторите поручение.</p>
              <button className="btn" disabled={busy || d.stage==='paused'}
                onClick={()=>{setCorrespondenceText('');void update({correspondenceText:''})}}>Очистить устаревший текст</button>
            </div>}
            {!d.correspondenceText && <p>Уточните тему и цель письма или введите текст ниже. Без проверяемой формулировки помощник не придумывает содержание.</p>}
            <button className="btn" disabled={!canSuggest} onClick={()=>void suggestWording()}>{suggesting?'Подбираем формулировку…':'Предложить нейтральную формулировку'}</button>
            {!state.localPlannerEnabled && <small>Явную просьбу можно составить без модели. Для свободной формулировки включите локальную модель в разделе «Три базы» или введите текст самостоятельно.</small>}
            {wordingError && <p role="alert" className="notice issue">{wordingError}</p>}
            {wording && <div className="stack registry-form">
              <b>Предложение · не сохранено и не проверено как факт</b>
              <small>{wording.method} · только тема вашего поручения, без фактов из документов</small>
              <p style={{whiteSpace:'pre-wrap'}}>{wording.text}</p>
              <button className="btn" disabled={busy||suggesting||dirtyBody} onClick={()=>{setCorrespondenceText(wording.text);setWording(undefined)}}>Перенести предложенный текст в редактор</button>
              <button className="btn" onClick={()=>setWording(undefined)}>Отклонить предложение</button>
            </div>}
            <label>Текст письма (черновик, не подтверждённые факты)
              <textarea rows={8} maxLength={6000} disabled={busy || suggesting || d.stage === 'paused'} value={correspondenceText} onChange={e=>setCorrespondenceText(e.target.value)}/>
            </label>
            <small>Текст будет вставлен в подтверждённый бланк с отметкой черновика. Проверьте все утверждения самостоятельно; подпись и отправка не выполняются.</small>
            {dirtyBody && <p role="status" className="notice">Есть несохранённый текст. Для сборки и скачивания сначала вставьте и проверьте его.</p>}
            <button className="btn primary" disabled={busy || d.stage === 'paused' || !correspondenceText.trim() || correspondenceText === d.correspondenceText} onClick={()=>update({correspondenceText, template: d.activeTemplate || template, templateRevision: d.templateRevision || d.templates.find(t=>t.id===d.activeTemplate)?.revision})}>Вставить и проверить текст письма</button>
            {!!d.correspondenceText && <button className="btn" disabled={busy || d.stage === 'paused'} onClick={()=>{setCorrespondenceText('');void update({correspondenceText:''})}}>Очистить сохранённый текст</button>}
          </div>}
          <h3>Источники данных</h3>
          {!!Object.keys(d.provisionalSuggestions || {}).length && !d.partial && <button className="btn" disabled={busy || d.stage === 'paused'} onClick={()=>void update({partial:true})}>Добавить предварительные значения в приложение к черновику</button>}
          {missing > 0 && (
            <div className="notice">
              Недостающие сведения оставлены пустыми. Источники и предварительные данные доступны здесь; подпись и выполнение работ не подтверждаются.
            </div>
          )}
          {d.pending?.map((doc) => (
            <button
              key={doc.id}
              className="result suggestion"
              onClick={() => open({ type: 'document', id: doc.id, editDocument:true })}
            >
              <b>Проверить «{doc.name}»</b>
              <small>Найдены поля · {doc.keys.join(', ')}</small>
            </button>
          ))}
          {companies.length > 1 && (
            <label>
              Организация
              <select
                value={d.activeCompany}
                onChange={(e) =>
                  update({
                    organization: e.target.value,
                    selections: {},
                    template: '',
                    record: '',
                    partial: false,
                  })
                }
              >
                <option value="">Выберите организацию</option>
                {companies.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} · {b.id.slice(0, 6)}
                  </option>
                ))}
              </select>
            </label>
          )}
          {sites.length > 0 && (
            <label>
              Объект
              <select
                value={d.activeBlock}
                onChange={(e) =>
                  update({ block: e.target.value, record: '', selections: {}, template: '', partial: false })
                }
              >
                <option value="">Выберите объект</option>
                {sites.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            Форма
            <select value={d.activeTemplate} onChange={(e) => update({ template: e.target.value, ...(type === "correspondence" ? { templateRevision: d.templates.find(t=>t.id===e.target.value)?.revision || "" } : {}) })}>
              <option value="">Выберите бланк</option>
              {d.type !== 'custom' && d.type !== 'correspondence' && <option value="builtin">Встроенный образец</option>}
              {d.templates.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>
          {type === 'correspondence' && d.activeTemplate && d.templates.some(t=>t.id===d.activeTemplate && t.revision!==d.templateRevision) && d.templateRevision && (
            <button className="btn" disabled={busy} onClick={()=>update({template:d.activeTemplate, templateRevision:d.templates.find(t=>t.id===d.activeTemplate)?.revision})}>Явно выбрать текущую редакцию бланка</button>
          )}
          {d.activeTemplate && d.activeTemplate !== 'builtin' && (
            <button className="source" onClick={() => open({ type: 'document', id: d.activeTemplate })}>
              Открыть бланк
            </button>
          )}
          {(d.authorityOptions.length > 1 || d.authority) && (
            <label>
              Основание подписи
              <select
                value={d.authority || ''}
                disabled={busy}
                onChange={(e) =>
                  update({
                    authority: e.target.value,
                    selections: Object.fromEntries(
                      Object.entries(selections).filter(
                        ([name]) => !['Подписант', 'ФИО', 'Приказ', 'Полномочия', 'Должность'].includes(name),
                      ),
                    ),
                  })
                }
              >
                <option value="">Автоматически при одном основании</option>
                {d.authority && !d.activeAuthority && (
                  <option disabled value={d.authority}>
                    Недоступно. Выберите снова
                  </option>
                )}
                {d.authorityOptions.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.person} · {o.position} · {o.permit} · {o.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {d.type !== 'custom' && d.type !== 'correspondence' &&
            d.activeBlock &&
            d.activeCompany &&
            (d.artifact.sha256 || Object.keys(d.preferences).length > 0) && (
              <details className="map-panel">
                <summary>Выбор для следующих поручений</summary>
                <p>
                  Только для этого вида документа, объекта и генподрядчика. Каждый раз проверяем доступность
                  бланка и срок полномочий.
                </p>
                {(['template', 'authority'] as const).map((target) => {
                  const label = target === 'template' ? 'бланк' : 'основание подписи'
                  const current = target === 'template' ? d.activeTemplate : d.activeAuthority
                  const remembered = d.preferences[target]
                  return (
                    <div key={target}>
                      {d.artifact.sha256 &&
                        current &&
                        current !== 'builtin' &&
                        remembered?.value !== current && (
                          <button className="source" disabled={busy} onClick={() => preference(target, true)}>
                            Запомнить {label}
                          </button>
                        )}
                      {remembered && (
                        <button className="source" disabled={busy} onClick={() => preference(target, false)}>
                          Забыть {label}
                        </button>
                      )}
                    </div>
                  )
                })}
              </details>
            )}
          {d.records.length > 0 && (
            <label>
              Запись журнала
              <select
                value={d.activeRecord}
                onChange={(e) => update({ record: e.target.value, selections: {} })}
              >
                <option value="">Выберите запись</option>
                {d.records.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.label}
                  </option>
                ))}
              </select>
            </label>
          )}
          {!!d.mappedParticipants?.context?.length && <div className="notice" data-testid="preliminary-participants">
            <b>Стороны договора · НЕ ПРОВЕРЕНО. Не подтверждение участия в работах</b>
            {d.mappedParticipants.context.map((item,index)=><div key={index} className="fact">
              <strong>{item.formalRole} по договору: {item.value}</strong>
              <small>{Object.values(d.mappedParticipants?.slots||{}).some(slot=>slot.formalRole===item.formalRole)
                ? 'Предварительное поле Word' : 'В приложении Word, поле бланка не заполнено'}</small>
              <button className="source" onClick={()=>open({type:'document',id:item.doc,ref:item.ref})}>
                {item.name} · {item.ref}
              </button>
            </div>)}
            {d.mappedParticipants.own && <button className="source" onClick={()=>open({type:'document',id:d.mappedParticipants!.own!.doc,ref:d.mappedParticipants!.own!.ref})}>
              Основание своей организации: {d.mappedParticipants.own.short} · {d.mappedParticipants.own.name}
            </button>}
          </div>}
          {!!d.mappedPlan?.context?.length && <div className="notice" data-testid="project-plan-context">
            <b>Проектная подготовка · не подтверждение выполнения</b>
            {d.mappedPlan.context.map((item, index) => <div key={index} className="fact">
              <strong>{item.key}: {item.value}</strong>
              {item.basisType === 'request' ? <small>Из поручения, не факт выполнения</small> :
                <button className="source" onClick={() => open({type:'document',id:item.doc,ref:item.ref})}>
                  {item.sourceType==='contract' ? 'ДОГОВОР · не проверено' : item.sourceType==='cover' ? 'ТИТУЛ РД · сверить' : item.sourceType==='execution' ? 'ЖУРНАЛ · сверить' : 'ПРОЕКТ · не факт'} · {item.name} · {item.ref}
                </button>}
            </div>)}
          </div>}
          {entries.map(([k, v]) => (
            <div key={k} className="fact">
              <b>{k}</b>
              {type !== 'correspondence' && (d.values[k].length > 1 || (!v && d.values[k].length)) ? (
                <select
                  value={v?.id || ''}
                  onChange={(e) => update({ selections: { ...selections, [k]: e.target.value } })}
                >
                  <option value="">Выберите значение</option>
                  {d.values[k].map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.value} — {o.name}
                    </option>
                  ))}
                </select>
              ) : v ? (
                <span>{v.value}</span>
              ) : (
                <span className="orange">Нет подтверждённых данных</span>
              )}
              {!v && d.provisionalSuggestions?.[k] && <div className="notice" data-testid="provisional-field">
                <b>Возможное значение · не проверено</b>
                <span>{d.provisionalSuggestions[k].value}</span>
                <button className="source" onClick={()=>open({type:'document',id:d.provisionalSuggestions![k].doc,ref:d.provisionalSuggestions![k].ref})}>{d.provisionalSuggestions[k].name} · {d.provisionalSuggestions[k].ref}</button>
              </div>}
              {k === 'Адресат' && !v && d.letterAddressee?.provisional && <div className="notice" data-testid="provisional-addressee">
                <b>Вставлено в черновик · НЕ ПРОВЕРЕНО</b>
                <span>{d.letterAddressee.provisional.value} ({d.letterAddressee.provisional.formalRole} по договору)</span>
                <button className="source" onClick={()=>open({type:'document',id:d.letterAddressee!.provisional!.doc,ref:d.letterAddressee!.provisional!.ref})}>{d.letterAddressee.provisional.name} · {d.letterAddressee.provisional.ref}</button>
                {d.letterAddressee.requisites && <>
                  <b>Реквизиты адресата · НЕ ПРОВЕРЕНО</b>
                  {Object.entries(d.letterAddressee.requisites.proof.fields).map(([label,field]) =>
                    <span key={label}>{label}: {field.value}{d.letterAddressee?.requisites?.wordAddress===label ? ' · в Word' : ' · в комплекте'}</span>)}
                  <button className="source" onClick={()=>open({type:'document',id:d.letterAddressee!.requisites!.doc,ref:d.letterAddressee!.requisites!.ref})}>{d.letterAddressee.requisites.name} · {d.letterAddressee.requisites.ref} · отдельная колонка</button>
                </>}
                {d.letterAddressee.ownImageProof && <>
                  <span>Шапка своей организации · OCR · НЕ ПРОВЕРЕНО: {d.letterAddressee.ownImageProof.proof.short}</span>
                  <button className="source" onClick={()=>open({type:'document',id:d.letterAddressee!.ownImageProof!.doc,ref:d.letterAddressee!.ownImageProof!.ref})}>{d.letterAddressee.ownImageProof.name} · ведущее изображение</button>
                </>}
              </div>}
              {k === 'Подписант' && !v && d.letterExecutive?.provisional && <div className="notice" data-testid="provisional-executive">
                <b>{d.letterExecutive.provisional.inCell ? "Печатное имя в черновике" : "Предложение в реестре"} · НЕ ПРОВЕРЕНО</b>
                <span>{d.letterExecutive.provisional.value} · полномочия и подпись не подтверждены</span>
                <button className="source" onClick={()=>open({type:'document',id:d.letterExecutive!.provisional!.doc,ref:d.letterExecutive!.provisional!.ref})}>{d.letterExecutive.provisional.name} · {d.letterExecutive.provisional.ref}</button>
              </div>}
              {!v && d.mappedProvisionalSuggestions?.[k] && <div className="notice" data-testid="mapped-provisional-field">
                <b>{d.mappedProvisionalSuggestions[k].inCell ? "Вставлено в черновик" : "Отдельное предложение (ячейка остаётся пустой)"} · НЕ ПРОВЕРЕНО</b>
                <span>{d.mappedProvisionalSuggestions[k].value}</span>
                <button className="source" onClick={()=>open({type:'document',id:d.mappedProvisionalSuggestions![k].doc,ref:d.mappedProvisionalSuggestions![k].ref})}>{d.mappedProvisionalSuggestions[k].name} · {d.mappedProvisionalSuggestions[k].ref}</button>
              </div>}
              {!v && d.mappedParticipants?.slots?.[k] && <div className="notice" data-testid="preliminary-participant-field">
                <b>В черновике · НЕ ПРОВЕРЕНО</b>
                <span>{d.mappedParticipants.slots[k].value}</span>
                <button className="source" onClick={()=>open({type:'document',id:d.mappedParticipants!.slots![k].doc,ref:d.mappedParticipants!.slots![k].ref})}>{d.mappedParticipants.slots[k].name} · {d.mappedParticipants.slots[k].ref}</button>
              </div>}
              {!v && d.mappedPlan?.slots?.[k] && <div className="notice">
                <b>В черновике · {d.mappedPlan.slots[k].basisType === 'request' ? 'ПОРУЧЕНИЕ' : d.mappedPlan.slots[k].sourceType === 'cover' ? 'ТИТУЛ РД · сверить' : d.mappedPlan.slots[k].diagramRole ? 'ПО СХЕМЕ · ' + d.mappedPlan.slots[k].diagramRole + ' / договор: ' + d.mappedPlan.slots[k].formalRole + ' · сверить' : 'ПРОЕКТ · не факт'}</b>
                <span>{d.mappedPlan.slots[k].value}{d.mappedPlan.slots[k].partialAddress && '; адрес не подтверждён'}</span>
              </div>}
              {v?.confirmed && (
                <small>
                  {v.original
                    ? v.confidence === 'text'
                      ? 'Текст источника'
                      : v.confidence === 'low'
                        ? 'Низкая уверенность OCR'
                        : 'OCR'
                    : 'Введено или исправлено вручную'}{' '}
                  · подтверждено {new Date(v.confirmed).toLocaleDateString('ru')}
                  {(v.validFrom || v.validTo) && ' · срок действия'}
                  {v.validFrom && ' с ' + v.validFrom}
                  {v.validTo && ' до ' + v.validTo}
                </small>
              )}
              {v?.doc === 'request' && <small>{type === 'correspondence' ? 'Текст принят пользователем · не источник фактов' : 'Из текста поручения'}</small>}
              {v && v.doc !== 'request' && (
                <button className="source" onClick={() => open({ type: 'document', id: v.doc, ref: v.ref })}>
                  {v.name} · {v.ref}
                </button>
              )}
            </div>
          ))}
          <button className="btn" onClick={() => open({ type: 'upload' })}>
            <Plus />
            Добавить источник
          </button>
        </div>
      </div>
      {!dirtyBody && <FollowUp id={id} />}
      <div className="footer draft-footer">
        <button
          className="btn danger"
          onClick={async () => {
            if (!remove) return setRemove(true)
            if (await save('/orders/' + id, undefined, 'DELETE')) close()
          }}
        >
          <Trash2 />
          {remove ? 'Подтвердить' : 'Удалить'}
        </button>
        {d.artifact.sha256 ? (
          <button
            disabled={busy || dirtyBody}
            className="btn primary"
            onClick={() => file('/orders/' + id + '/word', 'Черновик · ' + d.title + '.docx')}
          >
            <Download />
            Скачать Word
          </button>
        ) : (
          d.stage !== 'blocked' &&
          d.stage !== 'paused' && (
            <button
              disabled={busy || dirtyBody}
              className="btn primary"
              onClick={() =>
                command(
                  (d.type === 'aosr' || d.type === 'custom' || d.type === 'correspondence') && missing && !d.partial
                    ? 'Сделай из того, что есть'
                    : 'Повтори сборку',
                  id, undefined, undefined, true,
                )
              }
            >
              {(d.type === 'aosr' || d.type === 'custom' || d.type === 'correspondence') && missing && !d.partial
                ? 'Создать с пропусками'
                : d.failure
                  ? 'Повторить сборку'
                  : 'Собрать Word'}
            </button>
          )
        )}
      </div>
    </Modal>
  )
}

export function PrintedDraft({ id }: { id: string }) {
  const { p, base } = useApp()
  const digest = p.drafts.find((d) => d.id === id)?.artifact.sha256
  const [number, setNumber] = useState(1)
  const [image, setImage] = useState<{ count: number; image: string; sha256: string; page: number }>()
  const [error, setError] = useState('')
  const [zoom, setZoom] = useState(false)
  useEffect(() => {
    let live = true
    setError('')
    setImage(undefined)
    if (digest)
      request(base + '/orders/' + id + '/preview/' + number + '?sha=' + digest)
        .then((data) => {
          if (live && data.sha256 === digest) setImage(data)
        })
        .catch((err) => {
          if (live) setError(err.message)
        })
    return () => {
      live = false
    }
  }, [id, digest, number, base])
  const ready = image && image.sha256 === digest && image.page === number
  return (
    <Modal title="Проверка листов Word" wide>
      <div className="sheet-tools">
        <button className="btn" disabled={!ready || number === 1} onClick={() => setNumber((n) => n - 1)}>
          Назад
        </button>
        <b>{ready ? number + ' из ' + image.count : 'Лист ' + number}</b>
        <button
          className="btn"
          disabled={!ready || number === image?.count}
          onClick={() => setNumber((n) => n + 1)}
        >
          Далее
        </button>
        <button className="btn" disabled={!ready} onClick={() => setZoom((z) => !z)}>
          {zoom ? 'По ширине' : 'Увеличить'}
        </button>
      </div>
      <div className="print-area" key={number}>
        {error || !digest ? (
          <p role="alert">{error || 'Документ изменился. Проверьте текущую редакцию.'}</p>
        ) : ready ? (
          <img
            className={zoom ? 'zoomed' : ''}
            src={'data:image/png;base64,' + image.image}
            alt={'Лист ' + number}
          />
        ) : (
          <p role="status">Готовим изображение листа…</p>
        )}
      </div>
      <small className="sheet-note">
        Локальный просмотр через LibreOffice. При открытии в Word проверьте переносы и расположение подписей.
      </small>
    </Modal>
  )
}
