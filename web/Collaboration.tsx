import { useEffect, useRef, useState } from "react";
import { Modal } from "./Panels";
import { accountMode, download, request, useApp, type Detail } from "./model";

type Invitation = {
  id: string;
  project: string;
  projectName: string;
  organizationName: string;
  constructionRole: string;
  state: string;
  expires: number;
};
type Membership = {
  id: string;
  recipient: string;
  organizationName: string;
  construction_role: string;
  state: string;
  expires: number;
};
type Grant = {
  id: string;
  membership: string;
  doc: string;
  revision: string;
  lines: number[];
  allowOriginal: boolean;
  active: boolean;
  revoked: number | null;
};
type Source = {
  id: string;
  name: string;
  kind: string;
  revision: string;
  lineCount: number;
  allowOriginal: boolean;
};
type Excerpt = { line: number; ref: string; text: string };
type Read = Source & { excerpts: Excerpt[]; warning: string };
type Hit = Excerpt & { source: Source };
const enc = encodeURIComponent;
const date = (stamp: number) => new Date(stamp * 1000).toLocaleString("ru");
const statuses: Record<string, string> = {
  pending: "Ожидает принятия",
  accepted: "Принято",
  revoked: "Отозвано",
  declined: "Отклонено",
  expired: "Истекло",
};
const memberPath = (pid: string) =>
  "/collaboration/projects/" + enc(pid) + "/sources";
function useOperation() {
  const [working, setWorking] = useState(false),
    [error, setError] = useState("");
  const lock = useRef(false),
    alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  async function run(action: () => Promise<void>) {
    if (lock.current || !alive.current) return;
    lock.current = true;
    setWorking(true);
    setError("");
    try {
      await action();
    } catch (e) {
      if (alive.current) setError((e as Error).message);
    } finally {
      lock.current = false;
      if (alive.current) setWorking(false);
    }
  }
  return { working, error, run, alive };
}

function OwnerPanel() {
  const { p, state, base, busy, open, save } = useApp();
  const op = useOperation(),
    disabled = busy || op.working;
  const [members, setMembers] = useState<Membership[]>([]),
    [grants, setGrants] = useState<Grant[]>([]);
  const [offset, setOffset] = useState(0),
    [loaded, setLoaded] = useState(false);
  const [code, setCode] = useState(""),
    [block, setBlock] = useState(""),
    [member, setMember] = useState("");
  const [docId, setDocId] = useState(""),
    [detail, setDetail] = useState<Detail>();
  const [lines, setLines] = useState<number[]>([]),
    [original, setOriginal] = useState(false);
  const [confirm, setConfirm] = useState(""),
    [notice, setNotice] = useState("");
  const bindings = state.organizationBindings || [],
    memberRow = members.find((m) => m.id === member && m.state === "accepted");
  const superseded = new Set(p.docs.map((d) => d.replaces).filter(Boolean));
  const docs = p.docs.filter(
    (d) =>
      d.status === "confirmed" &&
      d.scope === "project" &&
      !superseded.has(d.id),
  );
  const chosen = docs.find((d) => d.id === docId);
  const current =
    chosen && detail?.id === chosen.id && detail.revision === chosen.revision
      ? detail
      : undefined;
  const resetDoc = () => {
    setDocId("");
    setDetail(undefined);
    setLines([]);
    setOriginal(false);
  };
  async function load(n = 0) {
    const [ms, gs] = await Promise.all([
      request(base + "/collaboration"),
      request(base + "/collaboration-sources?limit=50&offset=" + n),
    ]);
    setMembers(ms);
    setGrants(gs);
    setOffset(n);
    setLoaded(true);
  }
  useEffect(() => {
    resetDoc();
    setMember("");
    setConfirm("");
    setLoaded(false);
    setMembers([]);
    setGrants([]);
    void op.run(() => load());
  }, [base, p.version]);
  const total = current
    ? lines.reduce((n, i) => n + (current.lines[i]?.text.length || 0), 0)
    : 0;
  const canGrant =
    loaded && memberRow && current && lines.length > 0 && total <= 64000;
  return (
    <div className="stack">
      <p>
        Владелец: {p.blocks[0].name}. Приглашение даёт только сведения о
        проекте. Каждую редакцию и её строки вы открываете отдельно.
      </p>
      <button
        className="btn"
        disabled={disabled}
        onClick={() =>
          op.run(async () => {
            resetDoc();
            setMember("");
            setConfirm("");
            setLoaded(false);
            setMembers([]);
            setGrants([]);
            const fresh = await save("@/workspace", undefined, "GET");
            if (!fresh || fresh.project.id !== p.id)
              throw new Error("Рабочая область изменилась.");
            await load();
          })
        }
      >
        Обновить участников и доступы
      </button>
      {op.error && (
        <p className="notice issue" role="alert">
          {op.error}
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      <section className="stack registry-section">
        <h3>Пригласить участника</h3>
        <small>
          Попросите его создать одноразовый код в разделе «Входящие и доступные
          проекты». Приглашение действует 7 дней до принятия; роль карточки не
          расширяет права.
        </small>
        {!bindings.length && (
          <button
            className="btn"
            onClick={() => open({ type: "organization-registry" })}
          >
            Сначала привязать организацию
          </button>
        )}
        <label>
          Связанная карточка организации
          <select
            disabled={disabled}
            value={block}
            onChange={(e) => setBlock(e.target.value)}
          >
            <option value="">Выберите карточку</option>
            {bindings.map((b) => (
              <option key={b.block} value={b.block}>
                {b.name} · {b.role}
              </option>
            ))}
          </select>
        </label>
        <label>
          Одноразовый код участника
          <input
            type="password"
            autoComplete="off"
            spellCheck={false}
            maxLength={128}
            value={code}
            disabled={disabled}
            onChange={(e) => setCode(e.target.value)}
          />
        </label>
        <button
          className="btn primary"
          disabled={
            disabled ||
            !loaded ||
            !code.trim() ||
            !bindings.some((b) => b.block === block)
          }
          onClick={() =>
            op.run(async () => {
              const value = code.trim();
              setCode("");
              await request(base + "/collaboration", "POST", {
                code: value,
                block,
                version: p.version,
                capability: "viewer_summary",
              });
              setNotice("Приглашение создано. Участник должен его принять.");
              await load();
            })
          }
        >
          Создать приглашение
        </button>
      </section>
      <section className="stack registry-section">
        <h3>Участники</h3>
        {!members.length && (
          <small>{loaded ? "Нет участников" : "Загрузка…"}</small>
        )}
        {members.map((m) => (
          <div className="stack registry-form" key={m.id}>
            <b>{m.recipient}</b>
            <small>
              {m.organizationName} · {m.construction_role} ·{" "}
              {statuses[m.state] || m.state}
            </small>
            {m.state === "pending" && (
              <small>Принять до {date(m.expires)}</small>
            )}
            {m.state === "accepted" && (
              <small>
                Сведения о проекте и отдельно открытые источники; до отзыва.
              </small>
            )}
            {["pending", "accepted"].includes(m.state) &&
              (confirm === "m" + m.id ? (
                <>
                  <p className="notice issue">
                    Отзыв прекратит весь доступ участника. Уже полученные копии
                    удалить невозможно.
                  </p>
                  <div className="row wrap">
                    <button
                      className="btn danger"
                      disabled={disabled}
                      onClick={() =>
                        op.run(async () => {
                          await request(
                            base + "/collaboration/" + enc(m.id),
                            "DELETE",
                          );
                          setConfirm("");
                          setMember("");
                          resetDoc();
                          setNotice("Доступ участника отозван.");
                          await load();
                        })
                      }
                    >
                      Подтвердить отзыв участника
                    </button>
                    <button className="btn" onClick={() => setConfirm("")}>
                      Отмена
                    </button>
                  </div>
                </>
              ) : (
                <button
                  className="btn"
                  disabled={disabled}
                  onClick={() => setConfirm("m" + m.id)}
                >
                  Отозвать участника
                </button>
              ))}
          </div>
        ))}
      </section>
      <section className="stack registry-section">
        <h3>Открыть отдельные строки источника</h3>
        <small>
          Только действующий подтверждённый документ базы проекта. Общие
          библиотеки повторно передавать нельзя. Название файла, тип, редакция и
          ссылки выбранных строк также будут видны участнику. Выбирайте лишь то,
          что можно раскрыть.
        </small>
        <label>
          Принявший приглашение участник
          <select
            disabled={disabled || !loaded}
            value={memberRow ? member : ""}
            onChange={(e) => {
              setMember(e.target.value);
              resetDoc();
            }}
          >
            <option value="">Выберите участника</option>
            {members
              .filter((m) => m.state === "accepted")
              .map((m) => (
                <option key={m.id} value={m.id}>
                  {m.recipient} · {m.organizationName}
                </option>
              ))}
          </select>
        </label>
        <label>
          Подтверждённый локальный документ
          <select
            disabled={disabled || !memberRow}
            value={chosen ? docId : ""}
            onChange={(e) => {
              const id = e.target.value;
              resetDoc();
              setDocId(id);
              if (id)
                void op.run(async () => {
                  const d: Detail = await request(base + "/docs/" + enc(id));
                  if (
                    d.id !== id ||
                    d.revision !== docs.find((x) => x.id === id)?.revision ||
                    d.status !== "confirmed" ||
                    d.scope !== "project"
                  )
                    throw new Error(
                      "Редакция изменилась. Обновите рабочую область.",
                    );
                  setDetail(d);
                });
            }}
          >
            <option value="">Выберите документ</option>
            {docs.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} · v{d.version}
              </option>
            ))}
          </select>
        </label>
        {current && (
          <>
            <small>
              Редакция {current.revision}; выбрано строк: {lines.length}/100,
              символов: {total}/64000. По умолчанию не выбрана ни одна строка.
            </small>
            <div className="collaboration-lines">
              {current.lines.map((l, i) => (
                <label className="collaboration-line" key={i}>
                  <input
                    type="checkbox"
                    checked={lines.includes(i)}
                    disabled={
                      disabled ||
                      !l.text ||
                      l.text.length > 8000 ||
                      (!lines.includes(i) &&
                        (lines.length >= 100 || total + l.text.length > 64000))
                    }
                    onChange={(e) =>
                      setLines((old) =>
                        e.target.checked
                          ? [...old, i]
                          : old.filter((n) => n !== i),
                      )
                    }
                  />
                  <span>
                    <small>
                      Строка {i + 1} · {l.ref}
                    </small>
                    <span>{l.text}</span>
                  </span>
                </label>
              ))}
            </div>
            <label className="collaboration-line">
              <input
                type="checkbox"
                checked={original}
                disabled={disabled}
                onChange={(e) => setOriginal(e.target.checked)}
              />
              <span>
                Дополнительно разрешаю скачать ВЕСЬ оригинал (все страницы,
                скрытые данные, комментарии и метаданные, даже если строки не
                выбраны). Уже скачанную копию нельзя отозвать.
              </span>
            </label>
          </>
        )}
        <button
          className="btn primary"
          disabled={disabled || !canGrant}
          onClick={() =>
            op.run(async () => {
              if (!memberRow || !current || !canGrant) return;
              await request(base + "/collaboration-sources", "POST", {
                membership: memberRow.id,
                doc: current.id,
                revision: current.revision,
                projectVersion: p.version,
                lines,
                allowOriginal: original,
              });
              resetDoc();
              setNotice("Выбранные строки открыты участнику.");
              await load();
            })
          }
        >
          Предоставить выбранный доступ
        </button>
      </section>
      <section className="stack registry-section">
        <h3>История доступов</h3>
        <small>
          Отзыв блокирует будущие чтения. Старые копии и скриншоты не исчезают.
        </small>
        {grants.map((g) => (
          <div className="stack registry-form" key={g.id}>
            <b>
              {p.docs.find((d) => d.id === g.doc)?.name || "Источник " + g.doc}
            </b>
            <small>
              {members.find((m) => m.id === g.membership)?.recipient ||
                "Бывший участник"}{" "}
              · {g.active ? "Действует" : "Не действует"} · {g.lines.length}{" "}
              строк ·{" "}
              {g.allowOriginal ? "Весь оригинал разрешён" : "Без оригинала"}
            </small>
            <small>
              Редакция {g.revision}; строки{" "}
              {g.lines.map((n) => n + 1).join(", ")}
            </small>
            {g.revoked === null &&
              (confirm === "g" + g.id ? (
                <div className="row wrap">
                  <button
                    className="btn danger"
                    disabled={disabled}
                    onClick={() =>
                      op.run(async () => {
                        await request(
                          base + "/collaboration-sources/" + enc(g.id),
                          "DELETE",
                        );
                        setConfirm("");
                        setNotice("Доступ к источнику отозван.");
                        await load(offset);
                      })
                    }
                  >
                    Подтвердить отзыв источника
                  </button>
                  <button className="btn" onClick={() => setConfirm("")}>
                    Отмена
                  </button>
                </div>
              ) : (
                <button
                  className="btn"
                  disabled={disabled}
                  onClick={() => setConfirm("g" + g.id)}
                >
                  Отозвать источник
                </button>
              ))}
          </div>
        ))}
        <div className="row">
          <button
            className="btn"
            disabled={disabled || offset === 0}
            onClick={() => op.run(() => load(Math.max(0, offset - 50)))}
          >
            Предыдущие
          </button>
          <button
            className="btn"
            disabled={disabled || grants.length < 50 || offset >= 950}
            onClick={() => op.run(() => load(offset + 50))}
          >
            Следующие
          </button>
        </div>
      </section>
    </div>
  );
}

function MemberPanel() {
  const op = useOperation(),
    [inbox, setInbox] = useState<Invitation[]>([]),
    [projects, setProjects] = useState<Invitation[]>([]);
  const [contact, setContact] = useState<{ code: string; expires: number }>(),
    [pid, setPid] = useState(""),
    [sources, setSources] = useState<Source[]>([]);
  const [read, setRead] = useState<Read>(),
    [hits, setHits] = useState<Hit[]>([]),
    [limited, setLimited] = useState(false),
    [query, setQuery] = useState(""),
    [notice, setNotice] = useState(""),
    [leave, setLeave] = useState(false);
  const epoch = useRef(0),
    selected = projects.find((p) => p.project === pid),
    disabled = op.working;
  const clearContents = () => {
    setRead(undefined);
    setHits([]);
    setLimited(false);
  };
  async function load() {
    const now = epoch.current;
    setInbox([]);
    setProjects([]);
    setSources([]);
    setPid("");
    setLeave(false);
    setQuery("");
    clearContents();
    const [pending, accepted] = await Promise.all([
      request("/collaboration/invitations"),
      request("/collaboration/projects"),
    ]);
    if (epoch.current === now && op.alive.current) {
      setInbox(pending);
      setProjects(accepted);
    }
  }
  useEffect(() => {
    void op.run(load);
    const changed = () => {
      if (document.hidden) {
        epoch.current++;
        setContact(undefined);
        setInbox([]);
        setProjects([]);
        setSources([]);
        setPid("");
        setQuery("");
        clearContents();
        setLeave(false);
      } else void op.run(load);
    };
    document.addEventListener("visibilitychange", changed);
    return () => {
      epoch.current++;
      document.removeEventListener("visibilitychange", changed);
    };
  }, []);
  const choose = (id: string) => {
    setPid(id);
    setSources([]);
    setLeave(false);
    setQuery("");
    clearContents();
    if (id)
      void op.run(async () => {
        const now = epoch.current;
        const result: Source[] = await request(memberPath(id));
        if (now === epoch.current && op.alive.current) setSources(result);
      });
  };
  const openSource = (source: Source) => {
    clearContents();
    void op.run(async () => {
      const now = epoch.current;
      const value: Read = await request(memberPath(pid) + "/" + enc(source.id));
      if (value.id !== source.id || value.revision !== source.revision)
        throw new Error("Редакция изменилась. Обновите доступы.");
      if (now === epoch.current && op.alive.current) setRead(value);
    });
  };
  const safeName = (n: string) =>
    n
      .replace(/[\\/\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, "_")
      .slice(0, 140) || "Оригинал";
  const original = (source: Source) => {
    if (!source.allowOriginal) return;
    clearContents();
    void op.run(async () => {
      const now = epoch.current;
      const blob: Blob = await request(
        memberPath(pid) + "/" + enc(source.id) + "/file",
        "GET",
        undefined,
        true,
      );
      if (now === epoch.current && op.alive.current && !document.hidden)
        download(blob, safeName(source.name));
    });
  };
  return (
    <div className="stack">
      <p>
        Входящие приглашения и доступные проекты. Это отдельное чтение, без
        схемы, поручений, редактирования, общей библиотеки и доступа к
        остальному проекту.
      </p>
      {op.error && (
        <p role="alert" className="notice issue">
          {op.error} Обновите доступы.
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      <button className="btn" disabled={disabled} onClick={() => op.run(load)}>
        Обновить приглашения и доступы
      </button>
      <section className="stack registry-section">
        <h3>Мой одноразовый код</h3>
        <small>
          Передайте код вручную человеку, который приглашает вас. Код
          действителен 24 часа, используется один раз. Новый код отменяет
          предыдущий.
        </small>
        <button
          className="btn"
          disabled={disabled}
          onClick={() =>
            op.run(async () => {
              setContact(undefined);
              const now = epoch.current;
              const c = await request("/collaboration/code", "POST");
              if (now === epoch.current && op.alive.current) setContact(c);
            })
          }
        >
          Создать одноразовый код
        </button>
        {contact && (
          <>
            <label>
              Код для ручной передачи
              <input
                readOnly
                value={contact.code}
                autoComplete="off"
                spellCheck={false}
                onFocus={(e) => e.target.select()}
              />
            </label>
            <small>
              Действителен до {date(contact.expires)} или первого использования.
            </small>
            <button className="btn" onClick={() => setContact(undefined)}>
              Скрыть код
            </button>
          </>
        )}
      </section>
      <section className="stack registry-section">
        <h3>Входящие приглашения</h3>
        {!inbox.length && <small>Нет ожидающих приглашений.</small>}
        {inbox.map((i) => (
          <div className="stack registry-form" key={i.id}>
            <b>{i.projectName}</b>
            <small>
              {i.organizationName} · {i.constructionRole}
            </small>
            <small>
              Принять до {date(i.expires)}. Только сведения проекта и отдельно
              открытые источники.
            </small>
            <div className="row wrap">
              <button
                className="btn primary"
                disabled={disabled}
                onClick={() =>
                  op.run(async () => {
                    await request(
                      "/collaboration/invitations/" + enc(i.id) + "/accept",
                      "POST",
                    );
                    setNotice("Приглашение принято.");
                    setContact(undefined);
                    await load();
                  })
                }
              >
                Принять приглашение
              </button>
              <button
                className="btn"
                disabled={disabled}
                onClick={() =>
                  op.run(async () => {
                    await request(
                      "/collaboration/invitations/" + enc(i.id) + "/decline",
                      "POST",
                    );
                    setNotice("Приглашение отклонено.");
                    setContact(undefined);
                    await load();
                  })
                }
              >
                Отклонить
              </button>
            </div>
          </div>
        ))}
      </section>
      <section className="stack registry-section">
        <h3>Доступные проекты · только чтение</h3>
        <label>
          Приглашённый проект
          <select
            disabled={disabled}
            value={selected ? pid : ""}
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">Выберите доступный проект</option>
            {projects.map((p) => (
              <option key={p.id} value={p.project}>
                {p.projectName} · {p.organizationName}
              </option>
            ))}
          </select>
        </label>
        {selected && (
          <>
            <small>
              {selected.organizationName} · {selected.constructionRole} · до
              отзыва
            </small>
            <div className="row wrap">
              <button
                className="btn"
                disabled={disabled}
                onClick={() => choose(pid)}
              >
                Перечитать доступные источники
              </button>
              {leave ? (
                <>
                  <button
                    className="btn danger"
                    disabled={disabled}
                    onClick={() =>
                      op.run(async () => {
                        clearContents();
                        setSources([]);
                        await request(
                          "/collaboration/memberships/" + enc(selected.id),
                          "DELETE",
                        );
                        setNotice("Вы покинули проект.");
                        await load();
                      })
                    }
                  >
                    Подтвердить выход
                  </button>
                  <button
                    className="btn"
                    disabled={disabled}
                    onClick={() => setLeave(false)}
                  >
                    Отмена
                  </button>
                </>
              ) : (
                <button
                  className="btn"
                  disabled={disabled}
                  onClick={() => setLeave(true)}
                >
                  Покинуть проект
                </button>
              )}
            </div>
            <form
              className="row wrap"
              onSubmit={(e) => {
                e.preventDefault();
                clearContents();
                void op.run(async () => {
                  const now = epoch.current;
                  const result = await request(
                    memberPath(pid) + "/search?q=" + enc(query.trim()),
                  );
                  if (now === epoch.current && op.alive.current) {
                    setHits(result.results);
                    setLimited(result.limited);
                    setNotice(
                      result.results.length
                        ? "Найдены совпадения только в открытых строках."
                        : "В открытых строках совпадений нет.",
                    );
                  }
                });
              }}
            >
              <label>
                Поиск по открытым строкам
                <input
                  maxLength={128}
                  value={query}
                  disabled={disabled}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    clearContents();
                  }}
                />
              </label>
              <button className="btn" disabled={disabled || !query.trim()}>
                Найти
              </button>
            </form>
            {hits.map((h, i) => (
              <div
                className="stack registry-form"
                key={h.source.id + ":" + h.line + ":" + i}
              >
                <button
                  className="btn"
                  disabled={disabled}
                  onClick={() => openSource(h.source)}
                >
                  {h.source.name}
                </button>
                <small>
                  {h.ref} · строка {h.line + 1}
                </small>
                <span className="collaboration-text">{h.text}</span>
              </div>
            ))}
            {limited && (
              <small>Показаны первые 40 совпадений. Уточните запрос.</small>
            )}
            {!sources.length && (
              <small>Нет отдельно открытых источников.</small>
            )}
            {sources.map((s) => (
              <div className="stack registry-form" key={s.id}>
                <b>{s.name}</b>
                <small>
                  {s.lineCount} открытых строк ·{" "}
                  {s.allowOriginal ? "Оригинал разрешён" : "Без оригинала"}
                </small>
                <small>Редакция {s.revision}</small>
                <div className="row wrap">
                  <button
                    className="btn"
                    disabled={disabled}
                    onClick={() => openSource(s)}
                  >
                    Прочитать открытые строки
                  </button>
                  {s.allowOriginal && (
                    <button
                      className="btn"
                      disabled={disabled}
                      onClick={() => original(s)}
                    >
                      Скачать весь оригинал
                    </button>
                  )}
                </div>
              </div>
            ))}
            {read && (
              <div className="stack registry-form">
                <h3>{read.name}</h3>
                <small>
                  {read.warning} · редакция {read.revision}. Снимок на момент
                  последнего чтения.
                </small>
                {read.excerpts.map((l) => (
                  <div className="stack" key={l.line}>
                    <small>
                      {l.ref} · строка {l.line + 1}
                    </small>
                    <span className="collaboration-text">{l.text}</span>
                  </div>
                ))}
                <button className="btn" onClick={() => setRead(undefined)}>
                  Закрыть строки
                </button>
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}
export function Collaboration() {
  const [view, setView] = useState<"owner" | "member">("owner");
  if (!accountMode) return null;
  return (
    <Modal title="Совместная работа" wide>
      <div className="pad stack bases registry collaboration">
        <div className="row wrap">
          <button
            className={"btn " + (view === "owner" ? "primary" : "")}
            onClick={() => setView("owner")}
          >
            Мой проект
          </button>
          <button
            className={"btn " + (view === "member" ? "primary" : "")}
            onClick={() => setView("member")}
          >
            Входящие и доступные проекты
          </button>
        </div>
        {view === "owner" ? <OwnerPanel /> : <MemberPanel />}
      </div>
    </Modal>
  );
}
