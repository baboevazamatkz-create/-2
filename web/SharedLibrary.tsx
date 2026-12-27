import { useEffect, useState } from 'react'
import { BookOpen, Link2, RefreshCw, Download } from 'lucide-react'
import { Modal } from './Panels'
import {
  request,
  useApp,
  sharedOutputBlocked,
  type Doc,
  type SharedRevision,
  type Organization,
  type SharedDetail,
  type Block,
} from './model'

function promotionBlocks(doc: Doc, blocks: Block[], bound: Set<string>) {
  if (doc.status !== 'confirmed' || !['knowledge', 'organization'].includes(doc.scope)) return []
  if (
    !doc.kind.endsWith('_form') &&
    (doc.scope === 'knowledge' ? doc.kind !== 'standard' : !['card', 'authority'].includes(doc.kind))
  )
    return []
  const attached = blocks.filter((b) => doc.blocks.includes(b.id))
  if (attached.some((b) => ['object', 'section', 'part'].includes(b.type))) return []
  const orgs = attached.filter((b) => b.type === 'organization')
  if (doc.scope === 'knowledge') return orgs.length ? [] : attached.filter((b) => b.type === 'knowledge')
  return orgs.length === 1 && bound.has(orgs[0].id) ? orgs : []
}

export function SharedLibrary() {
  const { p, state, base, save, open, busy } = useApp()
  const [revisions, setRevisions] = useState<SharedRevision[]>([])
  const [organizations, setOrganizations] = useState<Organization[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [docId, setDoc] = useState('')
  const [sourceBlock, setSourceBlock] = useState('')
  const [revId, setRevision] = useState('')
  const [grantBlock, setGrantBlock] = useState('')
  const [confirmRevoke, setConfirmRevoke] = useState('')
  const bindings = state.organizationBindings || []
  const grants = state.sharedSources || []
  const bound = new Set(bindings.map((b) => b.block))
  const superseded = new Set(p.docs.map((d) => d.replaces).filter(Boolean))
  const eligible = p.docs.filter((d) => !superseded.has(d.id) && promotionBlocks(d, p.blocks, bound).length)
  const source = eligible.find((d) => d.id === docId)
  const sourceOptions = source ? promotionBlocks(source, p.blocks, bound) : []
  const available = revisions.filter(
    (r) =>
      r.available &&
      !r.revoked &&
      !grants.some((g) => g.available && (g.libraryRevision === r.id || g.digest === r.digest)),
  )
  const chosen = available.find((r) => r.id === revId)
  const grantOptions = chosen
    ? p.blocks.filter((b) =>
        chosen.scope === 'knowledge'
          ? b.type === 'knowledge'
          : b.type === 'organization' &&
            bindings.some((x) => x.block === b.id && x.organization === chosen.organization),
      )
    : []
  const disabled = loading || busy
  const projectName = (id: string) => state.projects.find((x) => x.id === id)?.name || id
  const ownerLabel = (r: SharedRevision) =>
    r.scope === 'knowledge'
      ? 'Личная база знаний'
      : 'Организация: ' +
        (organizations.find((o) => o.id === r.organization)?.name || r.organization || 'не указана')

  useEffect(() => {
    let current = true
    Promise.all([request('/shared-library'), request('/organizations')])
      .then(([rs, orgs]) => {
        if (current) {
          setRevisions(rs)
          setOrganizations(orgs)
        }
      })
      .catch((err: Error) => {
        if (current) setError(err.message)
      })
      .finally(() => {
        if (current) setLoading(false)
      })
    return () => {
      current = false
    }
  }, [])

  const load = async () => {
    const [rs, orgs] = await Promise.all([request('/shared-library'), request('/organizations')])
    setRevisions(rs)
    setOrganizations(orgs)
  }
  async function run(action: () => Promise<void>) {
    if (disabled) return
    setLoading(true)
    setError('')
    setMessage('')
    try {
      await action()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setLoading(false)
    }
  }
  const refresh = async () => {
    const fresh = await save('@/workspace', undefined, 'GET')
    if (!fresh) throw new Error('Не удалось обновить рабочую область.')
    if (fresh.project.id !== p.id) return
    await load()
    setDoc('')
    setSourceBlock('')
    setRevision('')
    setGrantBlock('')
    setConfirmRevoke('')
  }
  return (
    <Modal title="Общая библиотека">
      <div className="pad stack bases registry shared-library">
        <p>
          Утверждённую редакцию нормы, формы или документа организации можно явно подключать к нескольким
          своим проектам. Совпадение имени организации не даёт доступа. Это библиотека вашей сессии, не
          совместное использование между пользователями.
        </p>
        <button className="btn" disabled={disabled} onClick={() => run(refresh)}>
          <RefreshCw size={16} /> Обновить схему и библиотеку
        </button>
        {error && (
          <div className="registry-error" role="alert">
            {error} Обновите данные перед повтором.
          </div>
        )}
        {message && <p role="status">{message}</p>}
        <section className="stack registry-section">
          <h3>
            <BookOpen size={18} /> Сохранить редакцию из проекта
          </h3>
          <small>Проект: {p.blocks[0].name}. При сохранении локальный оригинал остаётся на месте.</small>
          {!eligible.length && (
            <p>
              Нет подходящих подтверждённых документов. Проверьте вид, область, привязки и зарегистрированную
              организацию; источники, связанные с объектом, нельзя переносить.
            </p>
          )}
          <label>
            Локальный документ
            <select
              disabled={disabled || !eligible.length}
              value={source ? docId : ''}
              onChange={(e) => {
                setDoc(e.target.value)
                setSourceBlock('')
              }}
            >
              <option value="">Выберите подтверждённый документ</option>
              {eligible.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} · {d.scope === 'knowledge' ? 'знания' : 'организация'} · v{d.version}
                </option>
              ))}
            </select>
          </label>
          {source && (
            <label>
              Исходная карточка
              <select
                disabled={disabled}
                value={sourceBlock}
                onChange={(e) => setSourceBlock(e.target.value)}
              >
                <option value="">Выберите карточку</option>
                {sourceOptions.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.id})
                  </option>
                ))}
              </select>
            </label>
          )}
          <button
            className="btn primary"
            disabled={disabled || !source || !sourceOptions.some((b) => b.id === sourceBlock)}
            onClick={() =>
              run(async () => {
                if (!source || !sourceOptions.some((b) => b.id === sourceBlock)) return
                const r: SharedRevision = await request(
                  base + '/docs/' + encodeURIComponent(source.id) + '/promote',
                  'POST',
                  {
                    scope: source.scope,
                    block: sourceBlock,
                    revision: source.revision,
                    version: p.version,
                  },
                )
                setDoc('')
                setSourceBlock('')
                setMessage(
                  'Редакция сохранена в библиотеке: ' +
                    r.id +
                    '. Подключение к другому проекту выполняется отдельно.',
                )
                await load()
              })
            }
          >
            Сохранить редакцию в библиотеку
          </button>
          <small>
            Сервер отдельно проверяет срок действия и применимость. Не все подтверждённые документы подходят.
          </small>
        </section>
        <section className="stack registry-section">
          <h3>Редакции библиотеки</h3>
          {loading && !revisions.length && <p>Загрузка…</p>}
          {!loading && !revisions.length && <p>Библиотека пуста.</p>}
          {revisions.map((r) => (
            <div className="stack registry-form shared-revision" key={r.id}>
              <b>{r.name}</b>
              <small>
                {ownerLabel(r)} {r.organization && ' · ID ' + r.organization}
              </small>
              <small>
                {state.kinds[r.kind] || r.kind} ·{' '}
                {r.revoked ? 'Отозвана' : r.available ? 'Доступна' : 'Недоступна'}
              </small>
              <small>
                Редакция: {r.id} · Библиотека: {r.library}
              </small>
              <small>
                Источник: {projectName(r.sourceProject)} ({r.sourceProject}) · документ {r.sourceDoc} ·
                редакция {r.sourceRevision}
              </small>
              <small>SHA-256: {r.digest}</small>
              {!r.revoked &&
                (confirmRevoke === r.id ? (
                  <>
                    <p className="notice issue">
                      Отзыв отключит эту редакцию во всех ваших проектах. Повторно подключить отозванную
                      редакцию нельзя. Ранее подготовленные результаты с ней могут стать недоступны. Исходный
                      локальный документ сохраняется.
                    </p>
                    <div className="row wrap">
                      <button
                        className="btn danger"
                        disabled={disabled}
                        onClick={() =>
                          run(async () => {
                            await request('/shared-library/' + encodeURIComponent(r.id), 'DELETE')
                            setConfirmRevoke('')
                            setMessage('Редакция отозвана.')
                            await refresh()
                          })
                        }
                      >
                        Подтвердить отзыв редакции
                      </button>
                      <button className="btn" disabled={disabled} onClick={() => setConfirmRevoke('')}>
                        Отмена
                      </button>
                    </div>
                  </>
                ) : (
                  <button className="btn danger" disabled={disabled} onClick={() => setConfirmRevoke(r.id)}>
                    Отозвать редакцию
                  </button>
                ))}
            </div>
          ))}
        </section>
        <section className="stack registry-section">
          <h3>
            <Link2 size={18} /> Подключить к текущему проекту
          </h3>
          <label>
            Редакция библиотеки
            <select
              disabled={disabled || !available.length}
              value={chosen ? revId : ''}
              onChange={(e) => {
                setRevision(e.target.value)
                setGrantBlock('')
              }}
            >
              <option value="">Выберите доступную редакцию</option>
              {available.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} · {ownerLabel(r)} ({r.id})
                </option>
              ))}
            </select>
          </label>
          {chosen && (
            <>
              {!grantOptions.length && (
                <p>
                  Нет совместимой карточки. Для базы организации сначала явно привяжите нужную
                  зарегистрированную организацию к карточке; одноимённая запись не считается той же.
                </p>
              )}
              <label>
                Целевая карточка
                <select
                  disabled={disabled || !grantOptions.length}
                  value={grantBlock}
                  onChange={(e) => setGrantBlock(e.target.value)}
                >
                  <option value="">Выберите совместимую карточку</option>
                  {grantOptions.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name} ({b.id})
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}
          <button
            className="btn primary"
            disabled={disabled || !chosen || !grantOptions.some((b) => b.id === grantBlock)}
            onClick={() =>
              run(async () => {
                if (!chosen || !grantOptions.some((b) => b.id === grantBlock)) return
                if (
                  !(await save('/shared-sources', {
                    revision: chosen.id,
                    block: grantBlock,
                    version: p.version,
                  }))
                )
                  throw new Error('Не удалось подключить редакцию.')
                setRevision('')
                setGrantBlock('')
                setMessage('Редакция подключена без повторной загрузки.')
              })
            }
          >
            Подключить выбранную редакцию
          </button>
          <button className="btn" disabled={disabled} onClick={() => open({ type: 'organization-registry' })}>
            Реестр организаций
          </button>
        </section>
        <section className="stack registry-section">
          <h3>Подключённые источники · {grants.length}</h3>
          {!grants.length && <p>Нет общих источников в этом проекте.</p>}
          {grants.length > 0 && (
            <p className="notice">
              {sharedOutputBlocked(state)
                ? 'Создание и выгрузка черновиков отключены. Действующие источники доступны для чтения; недоступную связь нужно проверить или отключить.'
                : 'Сервер разрешает черновики с общими редакциями; выдача зависит от актуальности оснований.'}{' '}
              Оригиналы общих редакций не редактируются через проект.
            </p>
          )}
          {grants.length > 0 && state.sharedIndex === true && state.semantic && (
            <button className="btn" disabled={disabled} onClick={() => run(async () => {
              await request(base + '/index', 'POST')
              await refresh()
              setMessage('Общий индекс проверен. Актуальный режим указан у каждой редакции.')
            })}>
              <RefreshCw size={16} /> Проверить и обновить индекс
            </button>
          )}
          {grants.map((g) => (
            <div className="stack registry-form" key={g.id}>
              {g.available ? (
                <>
                  <button className="base-file" onClick={() => open({ type: 'document', id: g.id })}>
                    <BookOpen size={16} />
                    <div>
                      <b>{g.name}</b>
                      <small>Только чтение · редакция {g.libraryRevision}</small>
                    </div>
                  </button>
                  <small>
                    Источник: {projectName(g.sourceProject)} · карточки {g.blocks.join(', ')}
                  </small>
                  <small>{g.indexMode === 'hybrid' ? 'Общий индекс E5 · ' + (g.vectors || 0) + ' векторов' : 'Текстовый поиск'}</small>
                </>
              ) : (
                <p className="notice issue">Связь недоступна · карточка {g.block}</p>
              )}
              <small>ID связи: {g.id}</small>
              <button
                className="btn"
                disabled={disabled}
                onClick={() =>
                  run(async () => {
                    if (
                      !(await save(
                        '/shared-sources/' + encodeURIComponent(g.id) + '?version=' + p.version,
                        undefined,
                        'DELETE',
                      ))
                    )
                      throw new Error('Не удалось отключить связь.')
                    setMessage('Связь отключена только в текущем проекте. Редакция в библиотеке сохранена.')
                  })
                }
              >
                Отключить от проекта
              </button>
            </div>
          ))}
        </section>
      </div>
    </Modal>
  )
}

export function SharedSourceView({ id, focus }: { id: string; focus?: string }) {
  const { base, state, file } = useApp()
  const [doc, setDoc] = useState<SharedDetail>()
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const grant = state.sharedSources?.find((g) => g.id === id)
  const available = grant?.available
  useEffect(() => {
    let current = true
    setDoc(undefined)
    setError('')
    request(base + '/docs/' + encodeURIComponent(id))
      .then((d: SharedDetail) => {
        if (!current) return
        if (d.shared !== true) {
          setError('Этот источник не является общей редакцией.')
          return
        }
        setDoc(d)
      })
      .catch((err: Error) => {
        if (current) setError(err.message)
      })
    return () => {
      current = false
    }
  }, [base, id, refresh, available])
  return (
    <Modal title={doc?.name || 'Общий источник'} wide>
      <div className="pad stack bases shared-source-view">
        <b>Общая редакция · только чтение</b>
        <button className="btn" onClick={() => setRefresh((n) => n + 1)}>
          <RefreshCw size={16} /> Перечитать источник
        </button>
        {error && (
          <p role="alert" className="notice issue">
            {error}
          </p>
        )}
        {!error && !doc && <p>Загрузка…</p>}
        {doc && (
          <>
            <small>
              Редакция библиотеки: {doc.libraryRevision} · ID связи: {doc.id}
            </small>
            <small>
              Источник: {state.projects.find((x) => x.id === doc.sourceProject)?.name || doc.sourceProject} ·
              документ {doc.sourceDoc} · исходная редакция {doc.sourceRevision}
            </small>
            <small>SHA-256: {doc.digest}</small>
            <button
              className="btn primary"
              onClick={() => file('/docs/' + encodeURIComponent(id) + '/file', doc.name)}
            >
              <Download /> Скачать оригинал
            </button>
            <p>
              Извлечённый текст и подтверждённые поля для сверки. Просмотр страниц этой общей редакции в
              интерфейсе пока не поддерживается: при необходимости скачайте оригинал.
            </p>
            <h3>Извлечённый текст</h3>
            {doc.lines.map((line, i) => (
              <div key={i} className={'registry-form ' + (focus === line.ref ? 'shared-marked' : '')}>
                <small>{line.ref}</small>
                <div>{line.text}</div>
              </div>
            ))}
            {!doc.lines.length && <p>Извлечённого текста нет.</p>}
            <h3>Подтверждённые поля</h3>
            {doc.facts
              .filter((f) => f.state === 'confirmed')
              .map((fact, i) => (
                <div key={i} className="registry-form">
                  <b>{fact.key}</b>
                  <div>{fact.value}</div>
                  <small>{fact.ref}</small>
                </div>
              ))}
            {doc.warnings.map((warning, i) => (
              <small key={i}>{warning}</small>
            ))}
          </>
        )}
      </div>
    </Modal>
  )
}
