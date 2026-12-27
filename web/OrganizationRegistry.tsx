import { useEffect, useState } from 'react'
import { Building2, Link2, RefreshCw } from 'lucide-react'
import { request, useApp, orgs, type Organization } from './model'
import { Modal } from './Panels'

/** Explicit registry selection. Names and project roles never imply permissions. */
export function OrganizationRegistry({ initialBlock }: { initialBlock?: string }) {
  const { p, state, save, busy } = useApp()
  const cards = p.blocks.filter((b) => b.type === 'organization' && Object.hasOwn(orgs, b.kind))
  const [block, setBlock] = useState(initialBlock || '')
  const [selected, setSelected] = useState('')
  const [records, setRecords] = useState<Organization[]>([])
  const [loaded, setLoaded] = useState(false)
  const [pending, setPending] = useState(true)
  const [error, setError] = useState('')
  const [name, setName] = useState('')
  // Preserve the version at the moment the edit is opened: a refresh never
  // silently rebases an old edit on a newer organization version.
  const [rename, setRename] = useState<{
    id: string
    version: number
    name: string
  } | null>(null)
  const card = cards.find((b) => b.id === block)
  const binding = state.organizationBindings?.find((b) => b.block === block)
  const disabled = pending || busy
  const load = async () => {
    const rows: Organization[] = await request('/organizations')
    setRecords(rows)
    setLoaded(true)
    return rows
  }

  useEffect(() => {
    let current = true
    request('/organizations')
      .then((rows: Organization[]) => {
        if (current) {
          setRecords(rows)
          setLoaded(true)
        }
      })
      .catch((err: Error) => current && setError(err.message))
      .finally(() => current && setPending(false))
    return () => {
      current = false
    }
  }, [])

  async function run(action: () => Promise<void>) {
    if (disabled) return
    setPending(true)
    setError('')
    try {
      await action()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setPending(false)
    }
  }

  // Refresh only after an explicit click; never retry a stale write or choose
  // an organization by name. Workspace may be newer in another browser tab.
  const refresh = () =>
    run(async () => {
      const fresh = await save('@/workspace', undefined, 'GET')
      if (!fresh) throw new Error('Не удалось обновить схему проекта. Повторите обновление.')
      if (fresh.project.id !== p.id) return
      await load()
      setSelected('')
      setRename(null)
    })
  const bindPath = '/organization-bindings/' + encodeURIComponent(block)
  const boundName = records.find((o) => o.id === binding?.organization)?.name || binding?.name
  return (
    <Modal title="Реестр организаций">
      <div className="pad stack bases registry">
        <p>
          Реестр хранит постоянные записи организаций вашей сессии. Карточка участника проекта и запись
          реестра — разные сущности. Связь устанавливается только вручную и не даёт прав доступа, не переносит
          документы и не объединяет базы.
        </p>
        <button className="btn" disabled={disabled} onClick={refresh}>
          <RefreshCw size={16} /> Обновить схему и реестр
        </button>
        {error && (
          <div className="registry-error" role="alert">
            {error} При необходимости обновите схему и реестр.
          </div>
        )}
        <section className="stack registry-section">
          <h3>
            <Building2 size={18} /> Записи реестра
          </h3>
          {!loaded && pending && <p role="status">Загрузка реестра…</p>}
          {loaded && records.length === 0 && <p>Нет зарегистрированных организаций. Создайте запись ниже.</p>}
          {records.map((o) => (
            <div className="registry-row" key={o.id}>
              <div>
                <b>{o.name}</b>
                <small>ID: {o.id}</small>
                <small>Версия {o.version}</small>
              </div>
              <button
                className="btn"
                disabled={disabled}
                aria-label={'Переименовать ' + o.name + ' · ' + o.id}
                onClick={() => {
                  setError('')
                  setRename({ ...o })
                }}
              >
                Переименовать
              </button>
            </div>
          ))}
          {rename && (
            <form
              className="stack registry-form"
              onSubmit={(event) => {
                event.preventDefault()
                run(async () => {
                  await request('/organizations/' + encodeURIComponent(rename.id), 'PATCH', {
                    name: rename.name.trim(),
                    version: rename.version,
                  })
                  setRename(null)
                  await load()
                })
              }}
            >
              <small>
                ID записи: {rename.id} · версия {rename.version}
              </small>
              <label>
                Новое название
                <input
                  value={rename.name}
                  required
                  maxLength={100}
                  disabled={disabled}
                  onChange={(e) => setRename({ ...rename, name: e.target.value })}
                />
              </label>
              <div className="row">
                <button className="btn primary" disabled={disabled || !rename.name.trim()}>
                  Сохранить название
                </button>
                <button type="button" className="btn" disabled={disabled} onClick={() => setRename(null)}>
                  Отмена
                </button>
              </div>
            </form>
          )}
          <form
            className="stack registry-form"
            onSubmit={(event) => {
              event.preventDefault()
              run(async () => {
                await request('/organizations', 'POST', { name: name.trim() })
                setName('')
                await load()
              })
            }}
          >
            <label>
              Название новой организации
              <input
                value={name}
                required
                maxLength={100}
                disabled={disabled}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <small>
              Одинаковое название не связывает записи. Каждая новая организация получит собственный ID.
            </small>
            <button className="btn primary" disabled={disabled || !name.trim()}>
              Создать запись
            </button>
          </form>
        </section>
        <section className="stack registry-section">
          <h3>
            <Link2 size={18} /> Привязка к текущему проекту
          </h3>
          <small>Проект: {p.blocks[0].name}</small>
          {!cards.length ? (
            <p>В проекте нет карточек организации с ролью участника строительства. Добавьте их на схеме.</p>
          ) : (
            <>
              <label>
                Карточка участника проекта
                <select
                  value={card ? block : ''}
                  disabled={disabled}
                  onChange={(e) => {
                    setBlock(e.target.value)
                    setSelected('')
                    setError('')
                  }}
                >
                  <option value="">Выберите карточку</option>
                  {cards.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name} · {b.kind} ({b.id})
                      {state.organizationBindings?.some((o) => o.block === b.id) ? ' — привязана' : ''}
                    </option>
                  ))}
                </select>
              </label>
              {card && (
                <div className="stack registry-form">
                  <small>
                    Локальная карточка: {card.name} · {card.kind}
                  </small>
                  {binding ? (
                    <>
                      <p role="status">
                        Привязана к записи реестра: <b>{boundName}</b>
                      </p>
                      <small>
                        ID: {binding.organization} · Роль карточки: {binding.role}
                      </small>
                      <button
                        className="btn"
                        disabled={disabled}
                        onClick={() =>
                          run(async () => {
                            if (!(await save(bindPath + '?version=' + p.version, undefined, 'DELETE')))
                              throw new Error('Привязку не удалось отключить.')
                            setSelected('')
                          })
                        }
                      >
                        Отключить привязку
                      </button>
                      <small>Чтобы выбрать другую организацию, сначала отключите эту связь.</small>
                    </>
                  ) : (
                    <>
                      <small>Карточка не привязана к реестру.</small>
                      <label>
                        Выберите запись реестра
                        <select
                          value={selected}
                          disabled={disabled || !loaded}
                          onChange={(e) => setSelected(e.target.value)}
                        >
                          <option value="">Выберите организацию</option>
                          {records.map((o) => (
                            <option key={o.id} value={o.id}>
                              {o.name} ({o.id})
                            </option>
                          ))}
                        </select>
                      </label>
                      <button
                        className="btn primary"
                        disabled={disabled || !records.some((o) => o.id === selected)}
                        onClick={() =>
                          run(async () => {
                            if (
                              !(await save(bindPath, {
                                organization: selected,
                                role: card.kind,
                                version: p.version,
                              }))
                            )
                              throw new Error('Привязку не удалось создать.')
                            setSelected('')
                          })
                        }
                      >
                        Привязать выбранную запись
                      </button>
                    </>
                  )}
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </Modal>
  )
}
