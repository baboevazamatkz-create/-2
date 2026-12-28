import { useEffect, useRef, useState } from 'react'
import { Archive, BookOpen, ArrowUp, FileSearch, Link2, History, ShieldCheck } from 'lucide-react'
import { request, useApp, type Outcome, type Draft, type Detail, fmt, sharedOutputBlocked } from './model'
import { Voice } from './Voice'
import { Modal } from './Panels'

export const tasks: Record<string, string> = {
  custom: 'Документ по загруженной форме',
  cost: 'Сумма и объём',
  offer: 'Коммерческое предложение',
  advance: 'Условия аванса',
  signers: 'Полномочия на подпись',
  checklist: 'Комплектность ПТО',
  act: 'Акт монтажа опоры',
  aosr: 'Акт скрытых работ',
  letter: 'Письмо о приостановлении',
  delay: 'Перенос сроков',
  search: 'Ответ по документам',
  spec: 'Спецификация',
}

export function FollowUp({ id }: { id?: string }) {
  const { busy, command } = useApp()
  const [text, set] = useState('')
  return (
    <form
      className="next-command"
      onSubmit={(e) => {
        e.preventDefault()
        if (text.trim()) {
          command(text, id)
          set('')
        }
      }}
    >
      <input
        maxLength={600}
        value={text}
        onChange={(e) => set(e.target.value)}
        aria-label="Продолжить поручение"
        placeholder="Уточните задачу или задайте вопрос…"
      />
      <Voice write={set} />
      <button className="icon send" title="Продолжить" disabled={busy || !text.trim()}>
        <ArrowUp />
      </button>
    </form>
  )
}
export function Answer({ query, result }: { query: string; result: Outcome }) {
  const { p, open, command, busy, state } = useApp()
  const suggestion = result.intent.startsWith('suggest_') ? result.intent.slice(8) : ''
  const form = result.formSuggestion
  const sources = result.sources.filter(
    (s, i, list) => list.findIndex((v) => v.doc === s.doc && v.ref === s.ref) === i,
  )
  return (
    <Modal title={tasks[result.intent] || 'Уточнение задачи'}>
      <section className="answer-panel stack">
        <small>
          {p.blocks[0].name} · {result.method}
        </small>
        <b>{query}</b>
        <div className="reply-body">{result.answer}</div>
        {suggestion && (
          <button
            className="btn primary"
            disabled={busy || sharedOutputBlocked(state)}
            onClick={() => command(query, undefined, suggestion)}
          >
            Подготовить черновик
          </button>
        )}
        {form && (
          <div className="stack">
            <p>Поручение после уточнения: {form.query}</p>
            <button className="btn primary" disabled={busy || sharedOutputBlocked(state)}
              onClick={() => command(form.query, undefined, undefined, { id: form.id, revision: form.revision, digest: form.digest })}>
              Подтвердить форму и подготовить черновик
            </button>
          </div>
        )}
        {sources.length > 0 && (
          <>
            <h3>Источники · {sources.length}</h3>
            {sources.map((s) => (
              <button
                key={s.doc + s.ref}
                className="source"
                onClick={() => open({ type: 'document', id: s.doc, ref: s.ref })}
              >
                <Link2 />
                {s.name} · версия {s.version} · {s.ref}{s.provisional && ' · Автоматически прочитано, не проверено'}
              </button>
            ))}
          </>
        )}
        <button className="source" onClick={() => open({ type: 'search', query })}>
          <FileSearch />
          Искать в документах
        </button>
      </section>
      <FollowUp />
    </Modal>
  )
}

type ReviewSettings = {
  kind: string
  scope: string
  mapping: Record<string, string>
  replaces?: string
}
export function SourceSetup({
  doc,
  settings,
  change,
  focus,
}: {
  doc: Detail
  settings: ReviewSettings
  change: (s: ReviewSettings) => void
  focus: (s: string) => void
}) {
  const { p, state, base } = useApp()
  const slots = (doc.slots || []).filter(s => !s.plainBody || settings.kind === "letter_form")
  const [hints, setHints] = useState<Record<string, string>>({})
  useEffect(() => {
    setHints({})
    if (!state.semantic || doc.status !== 'review' || !doc.slots?.some((s) => !s.key)) return
    let current = true
    request(base + '/docs/' + doc.id + '/hints?revision=' + encodeURIComponent(doc.revision))
      .then((result) => {
        if (current) setHints(result)
      })
      .catch(() => {
        // The dictionary and manual mapping remain available without E5.
      })
    return () => {
      current = false
    }
  }, [base, doc, state.semantic])
  const old = p.docs.filter(
    (d) =>
      d.version < doc.version &&
      d.name === doc.name &&
      d.status === 'confirmed' &&
      d.kind === settings.kind &&
      d.scope === settings.scope,
  )
  return (
    <>
      <div className="source-setup">
        <label>
          Назначение
          <select
            value={settings.kind}
            onChange={(e) => change({ ...settings, kind: e.target.value, replaces: undefined })}
          >
            {Object.entries(state.kinds).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          Область данных
          <select
            value={settings.scope}
            onChange={(e) =>
              change({
                ...settings,
                scope: e.target.value,
                replaces: undefined,
              })
            }
          >
            {Object.entries(state.scopes).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
      </div>
      {old.length > 0 && (
        <label>
          Замена редакции
          <select
            value={settings.replaces || ''}
            onChange={(e) => change({ ...settings, replaces: e.target.value || undefined })}
          >
            <option value="">Не указывать замену</option>
            {old.map((d) => (
              <option key={d.id} value={d.id}>
                Заменяет версию {d.version}
              </option>
            ))}
          </select>
        </label>
      )}
      {settings.kind === 'letter_form' && !slots.some(s => settings.mapping[s.id] === 'Текст письма') && (
        <div className="notice">
          <b>Где разместить текст письма?</b>
          {slots.filter(s => s.plainBody).length === 1 ? (
            <button className="btn primary" type="button" onClick={() => {
              const slot = slots.find(s => s.plainBody)!
              focus(slot.ref)
              change({ ...settings, mapping: { ...settings.mapping, [slot.id]: 'Текст письма' } })
            }}>Использовать найденный пустой абзац</button>
          ) : slots.length ? (
            <p>Выберите нужное место в карте ниже, затем подтвердите данные. Бланк не заменяется учебным.</p>
          ) : (
            <p>Добавьте пустой абзац или метку {'{{Текст письма}}'} в исходный DOCX и загрузите новую редакцию.</p>
          )}
        </div>
      )}
      {slots.length > 0 && (
        <details className="map-panel" open={doc.status === 'review'}>
          <summary>
            Карта полей · {slots.filter((s) => settings.mapping[s.id]).length} из {slots.length}
          </summary>
          <p>
            Нажмите на координату для сверки. Проверяйте бланк и реквизиты до подтверждения. Если это пример,
            выберите «Образец или входящий документ». Для обычного фирменного бланка выберите один пустой абзац и назначьте ему «Текст письма».
          </p>
          {slots.map((s, i) => (
            <div key={s.id} className="map-entry">
              <button className="source" onClick={() => focus(s.ref)}>
                <b>{s.label}</b>
                <small>
                  {s.ref}
                  {s.learned && ' · по версии ' + s.learned}
                </small>
              </button>
              <select
                aria-label={'Поле формы ' + (i + 1)}
                value={settings.mapping[s.id] || ''}
                onFocus={() => focus(s.ref)}
                onChange={(e) =>
                  change({
                    ...settings,
                    mapping: { ...settings.mapping, [s.id]: e.target.value },
                  })
                }
              >
                <option value="">Не заполнять</option>
                {state.keys.filter(k => !s.plainBody || k === "Текст письма").map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
              {!s.plainBody && hints[s.id] && !settings.mapping[s.id] && (
                <button
                  className="source field-hint"
                  type="button"
                  onClick={() => {
                    focus(s.ref)
                    change({
                      ...settings,
                      mapping: { ...settings.mapping, [s.id]: hints[s.id] },
                    })
                  }}
                >
                  Подсказка E5 · выбрать «{hints[s.id]}»
                </button>
              )}
            </div>
          ))}
        </details>
      )}
      {doc.history?.some((h) => h.checked) && (
        <details className="map-panel">
          <summary>Предыдущие решения</summary>
          {doc.history
            .filter((h) => h.checked)
            .map((h, i) => (
              <p key={i}>
                {fmt(h.checked!)} · {h.reviewer} · {h.status === 'rejected' ? 'Отклонено' : 'Подтверждено'}
              </p>
            ))}
        </details>
      )}
    </>
  )
}

export function DraftStatus({ draft: d, unsaved = false }: { draft: Draft; unsaved?: boolean }) {
  const { command, busy, file, open, state, p, base, tell } = useApp()
  const [fieldHints, setFieldHints] = useState<Record<string, string>>({})
  const [hintBusy, setHintBusy] = useState('')
  const contextKey = p.id + ':' + d.id + ':' + p.version
  const activeHint = useRef(contextKey)
  activeHint.current = contextKey
  useEffect(() => {
    setFieldHints({})
    setHintBusy('')
  }, [contextKey])
  async function suggestField(field: string) {
    const key = contextKey
    setHintBusy(field)
    try {
      const result = await request(base + '/orders/' + d.id + '/form-field-suggestion', 'POST', {version:p.version,field})
      if (activeHint.current !== key) return
      const suggestion = result.suggestion
      setFieldHints(prev => ({...prev,[field]: suggestion
        ? 'Подсказка: '+suggestion.key+(suggestion.participant ? ' · '+suggestion.participant : '')+' (не применено)'
        : 'Модель не выбрала однозначный вариант. Поле остаётся пустым.'}))
    } catch (e) {
      if (activeHint.current === key) tell((e as Error).message)
    } finally {
      if (activeHint.current === key) setHintBusy('')
    }
  }
  if (sharedOutputBlocked(state))
    return <div className="notice issue">Выдача черновика с общими источниками заблокирована.</div>
  return (
    <>
      {d.failure && (
        <div role="alert" className="notice">
          {d.failure}
        </div>
      )}
      {d.warnings.map((w) => (
        <div className="notice" key={w}>
          {w}
        </div>
      ))}
      {d.conflicts.map((w) => (
        <div key={w} className="notice issue">
          {w}
        </div>
      ))}
      {!!d.formFieldMap?.length && (
        <details className="map-panel">
          <summary>Карта полей формы · {d.formFieldMap.length}</summary>
          <p>Смысловые подсказки не являются подтверждёнными значениями. Неясные поля оставлены пустыми.</p>
          {d.formFieldMap.map(h => (
            <div key={h.field}>
              <b>{h.field}</b>
              <small>{h.labelCoordinate.ref} → {h.valueCoordinate.ref}</small>
              <p>{h.canonical || 'Смысл уточнить'}{h.participantRoles.length ? ' · ' + h.participantRoles.join(' / ') : ''}{h.confidence === 'manual' ? ' · нужна проверка' : ' · распознано автоматически'}</p>
              <small>{({planned:'Подсказка источника: проектные сведения',actual:'Подсказка источника: фактические сведения',normative:'Подсказка источника: регламент',contract_party:'Подсказка источника: договор',organization:'Подсказка источника: карточка организации',manual:'Вручную уточнить источник'} as Record<string,string>)[h.sourceRole] || 'Вручную уточнить источник'}</small>
              {h.confidence === 'manual' && h.choices.length > 1 && state.localPlannerAvailable && state.localPlannerEnabled && (
                <button type="button" className="btn" disabled={busy || unsaved || Boolean(hintBusy)} onClick={() => suggestField(h.field)}>
                  {hintBusy === h.field ? 'Уточняю…' : 'Подсказка локального ИИ'}
                </button>
              )}
              {fieldHints[h.field] && <p role="status">{fieldHints[h.field]}</p>}
            </div>
          ))}
        </details>
      )}
      {d.artifact.sha256 && !unsaved && (
        <div className="file-proof">
          <ShieldCheck />
          <div>
            <b>Файл Word собран · содержимое не утверждено</b>
            <small>
              {Math.ceil((d.artifact.size || 0) / 1024)} КБ · SHA-256 {d.artifact.sha256.slice(0, 12)}…
            </small>
          </div>
        </div>
      )}
      {d.artifact.sha256 && !unsaved && (
        <div className="document-tools">
          {state.canPreview && (
            <button className="btn" onClick={() => open({ type: 'sheets', id: d.id })}>
              <BookOpen />
              Посмотреть листы
            </button>
          )}
          <button
            className="btn"
            onClick={() => file('/orders/' + d.id + '/package', 'ПТО · ' + d.title + '.zip')}
          >
            <Archive />
            Скачать комплект ПТО
          </button>
          <small>
            ZIP для внутренней проверки. Включает черновик, перечень пробелов и полные оригиналы
            использованных источников.
          </small>
        </div>
      )}
      {d.requirements.length > 0 && (
        <details className="map-panel">
          <summary>Требования к комплекту · {d.requirements.length}</summary>
          {d.requirements.map((item, i) => (
            <div key={i}>
              <p>{item.value}</p>
              <button
                className="source"
                onClick={() => open({ type: 'document', id: item.doc, ref: item.ref })}
              >
                {item.name} · {item.ref}
              </button>
            </div>
          ))}
        </details>
      )}
      {d.type !== 'custom' && d.type !== 'correspondence' && (
        <div className="quick-follow">
          <button
            disabled={busy}
            onClick={() =>
              command(
                d.type === 'act' || d.type === 'aosr'
                  ? 'Кто должен подписать этот акт?'
                  : 'Кто подписывает письмо?',
                d.id,
              )
            }
          >
            Кто подписывает?
          </button>
          <button disabled={busy} onClick={() => command('Проверь комплектность', d.id)}>
            Комплектность
          </button>
        </div>
      )}
      <details className="map-panel">
        <summary>
          <History size={14} /> Ход поручения
        </summary>
        <p>{d.query}</p>
        <ol>
          {d.plan.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ol>
        {d.events?.map((e, i) => (
          <p key={i}>
            <b>{e.action}</b> · {e.detail}
          </p>
        ))}
      </details>
    </>
  )
}
