import { useEffect, useRef, useState } from 'react'
import { useApp, sharedOutputBlocked, hasSharedSources, type Outcome, type FormChoice, type Source, type State } from './model'

type LetterheadSuggestion = FormChoice & { title: string; query: string; slot: string; ref: string; layoutOnly: true }

function sourceCurrent(source: Source, state: State) {
  const own = state.project.docs.find(d => d.id === source.doc)
  if (own) {
    if (state.project.docs.some(d => d.replaces === source.doc)) return false
    return own.version === source.version && (!source.revision || own.revision === source.revision)
      && own.status === (source.sourceStatus ?? (source.provisional ? 'review' : 'confirmed'))
  }
  const shared = state.sharedSources?.find(d => d.id === source.doc && d.available)
  return Boolean(shared?.available && shared.version === source.version &&
    (!source.revision || shared.revision === source.revision))
}
function ChatDetails({ result, sources, open }: { result: Outcome; sources: Source[]; open: ReturnType<typeof useApp>['open'] }) {
  const [expanded, setExpanded] = useState(Boolean(result.expanded))
  useEffect(() => { setExpanded(Boolean(result.expanded)) }, [result.expanded])
  return <details className="chat-details" open={expanded}>
    <summary onClick={event=>{event.preventDefault();setExpanded(v=>!v)}}>{sources.length ? 'Источники' : 'Подробности'}</summary>
    {expanded && <>
      {!!result.summary && !result.expanded && <div className="chat-full-answer">{result.answer}</div>}
      {!!sources.length && <div className="chat-sources">{sources.map((s,index)=><button className="source" key={s.doc+s.ref} onClick={()=>open({type:'document',id:s.doc,ref:s.ref})}>{index+1}. {s.name} · версия {s.version} · {s.ref}{s.provisional && ' · Автоматически прочитано, не проверено'}</button>)}</div>}
    </>}
  </details>
}
export function ChatHistory() {
  const { chat, p, open, file, command, busy, state } = useApp()
  const last = useRef<HTMLDivElement>(null)
  useEffect(() => { if (last.current) last.current.scrollTop = last.current.scrollHeight }, [chat])
  if (!chat.length) return null
  return <div className="chat-history" ref={last} role="log" aria-label="Чат помощника" tabIndex={0}>
    {chat.map(turn => {
      const retained = turn.result
      const stale = retained?.sources.some(s => !sourceCurrent(s,state))
      const result = stale ? undefined : retained
      const draft = p.drafts.find(d => d.id === result?.draft)
      const suggestion = result?.intent.startsWith('suggest_') ? result.intent.slice(8) : ''
      const form = result?.formSuggestion
      const letterhead = (result as (Outcome & {letterheadSuggestion?: LetterheadSuggestion}) | undefined)?.letterheadSuggestion
      const sources = result?.sources.filter((s,i,list) => list.findIndex(v=>v.doc===s.doc && v.ref===s.ref)===i)
      return <article className="chat-turn" key={turn.id} data-testid="chat-turn">
        <div className="chat-user"><small>Вы</small><div>{turn.query}</div></div>
        <div className="chat-assistant"><small>Помощник</small>
          {turn.pending ? <div role="status">Выполняю поручение… Можно продолжать работу в других разделах.</div> : turn.error ? <div role="alert">{turn.error}</div> : stale ? <div>Ответ скрыт: источник изменился или больше недоступен. Повторите исходный вопрос.</div> : result && <>
            <div className="reply-body">{(result.expanded ? result.answer : result.summary || result.answer) || (draft ? (draft.artifact.sha256 ? 'Черновик подготовлен.' : 'Черновик создан.') : '')}</div>
            {turn.notice && turn.notice!=='Результат поручения получен с сервера.' && <div role="status">{turn.notice}</div>}
            {draft && <div className="chat-draft"><b>{draft.title}<small>{draft.stage === 'blocked' ? 'Не хватает оснований' : 'Текущая редакция черновика'}</small></b><button className="btn" onClick={()=>{
              open({type:'draft',id:draft.id})
              if(result.focus) open({type:'document',id:result.focus.doc,ref:result.focus.ref,field:result.focus.field})
            }}>Открыть</button></div>}
            {result.draft && !draft && <small>{turn.notice === 'Результат поручения получен с сервера.' ? 'Поручение сохранено. Обновляется список черновиков.' : 'Черновик больше недоступен.'}</small>}
            {suggestion && <button className="btn primary" disabled={busy||sharedOutputBlocked(state)} onClick={()=>command(turn.query,undefined,suggestion)}>Подготовить черновик</button>}
            {form && <div><p>Поручение после уточнения: {form.query}</p><button className="btn primary" disabled={busy||sharedOutputBlocked(state)} onClick={()=>command(form.query,undefined,undefined,{id:form.id,revision:form.revision,digest:form.digest})}>Подтвердить форму и подготовить черновик</button></div>}
            {letterhead && <div><p>{letterhead.title} · {letterhead.ref}. Только разметка, данные не подтверждаются.</p><button className="btn primary" disabled={busy||sharedOutputBlocked(state)} onClick={()=>command(letterhead.query,undefined,undefined,{id:letterhead.id,revision:letterhead.revision,digest:letterhead.digest,slot:letterhead.slot,layoutOnly:true} as FormChoice)}>Использовать этот бланк (только разметка)</button></div>}
            {(!!sources?.length || !!result.summary && !result.expanded) && <ChatDetails result={result} sources={sources||[]} open={open}/>}
            {result.kind==='spec' && <div className="chat-spec"><b>Позиций: {p.spec.length}</b><button className="btn" disabled={!p.spec.length||hasSharedSources(state)} onClick={()=>file('/specification','Спецификация.xlsx')}>В Excel</button></div>}
            {result.kind==='search' && <button className="btn" onClick={()=>open({type:'search',query:turn.query})}>Искать в документах</button>}
          </>}
        </div>
      </article>
    })}
  </div>
}
