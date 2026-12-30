import { useEffect, useRef, useState } from 'react'
import { Download, FileText } from 'lucide-react'
import { useApp, sharedOutputBlocked, hasSharedSources, type Outcome, type FormChoice, type Source, type State, type Draft } from './model'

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
      {result.aiRoute && <small title={result.method}>{({core:'Проверяемое ядро', 'core-fallback':'Ядро · модель недоступна или не дала безопасного понимания', 'local-intent':'Локальная модель · понимание запроса; проверяемое ядро · ответ', 'local-intent+presentation':'Локальная модель · понимание и выбор изложения; факты проверены ядром', 'local-model':'Локальная модель · проверяемый результат', 'external-manual':'Внешняя модель · вручную запрошенная интерпретация'} as Record<string,string>)[result.aiRoute] || result.aiRoute}{result.aiModel&&' · '+result.aiModel}</small>}
      {!!result.summary && !result.expanded && <div className="chat-full-answer">{result.answer}</div>}
      {!!sources.length && <div className="chat-sources">{sources.map((s,index)=><button className="source" key={s.doc+s.ref} onClick={()=>open({type:'document',id:s.doc,ref:s.ref})}>{index+1}. {s.name} · версия {s.version} · {s.ref}{s.provisional && ' · Автоматически прочитано, не проверено'}</button>)}</div>}
    </>}
  </details>
}
function DraftAttachment({draft,result}: {draft: Draft; result: Outcome}) {
  const {file,open,state,busy}=useApp()
  const [sending,setSending]=useState(false)
  const newest=!result.artifactSha || result.artifactSha===draft.artifact.sha256
  const ready=Boolean(draft.artifact.sha256) && newest && !sharedOutputBlocked(state)
  const blanks=draft.blankFields || Object.entries(draft.fields).filter(([,v])=>!v).map(([key],i)=>({key,label:key,number:i+1,canonical:key,filled:false,manual:false}))
  const list=(items:typeof blanks,full=false)=>items.map(v=> <li key={v.key} title={v.label}>{full||v.label.length<=75?v.label:'Поле '+v.number+' · '+v.label.slice(0,65).trimEnd()+'…'}</li>)
  const example=blanks.length>0?(blanks[0].label.length>75?'Поле '+blanks[0].number:blanks[0].label):''
  async function saveWord() {
    if(!ready || sending)return
    setSending(true)
    try { await file('/orders/'+draft.id+'/word?sha='+encodeURIComponent(draft.artifact.sha256||''),draft.title+'.docx') }
    finally { setSending(false) }
  }
  return <>
    <div className="chat-draft chat-file" data-draft-id={draft.id}>
      <FileText size={24} aria-hidden="true"/>
      <b>{draft.title}<small>{ready ? 'Word · '+Math.max(1,Math.round((draft.artifact.size||0)/1024))+' КБ' : !newest ? 'Есть обновлённая редакция' : draft.stage==='blocked' ? 'Нужно уточнение' : 'Файл пока не готов'}</small></b>
      {ready ? <button className="btn primary" disabled={sending || busy} onClick={saveWord}><Download size={16}/>{sending?'Скачивание…':'Скачать Word'}</button>
       : !newest ? null : <button className="btn" onClick={()=>open({type:'draft',id:draft.id})}>Уточнить форму</button>}
    </div>
    {newest&&result.focus&&<button className="btn" onClick={()=>{open({type:'draft',id:draft.id});open({type:'document',id:result.focus!.doc,ref:result.focus!.ref,field:result.focus!.field})}}>Исправить источник</button>}
    {newest&&blanks.length>0&&<div className="draft-missing">
      <small>Не заполнено: {blanks.length}</small>
      <ul>{list(blanks.slice(0,5))}</ul>
      {blanks.length>5&&<details><summary>Ещё {blanks.length-5}</summary><ul>{list(blanks.slice(5),true)}</ul></details>}
      <small>Сообщите недостающие данные в чате, и я пришлю обновлённый файл. Например: «{example}: …».</small>
    </div>}
  </>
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
            <div className="reply-body">{draft?.artifact.sha256 && result.kind==='draft'
              ? ((result.intent==='draft_fill'||result.focus) && result.answer ? result.answer : 'Документ подготовлен.')
              : ((result.expanded ? result.answer : result.summary || result.answer) || (draft ? 'Черновик создан.' : ''))}</div>
            {turn.notice && turn.notice!=='Результат поручения получен с сервера.' && <div role="status">{turn.notice}</div>}
            {draft && <DraftAttachment draft={draft} result={result}/>}
            {result.draft && !draft && <small>{turn.notice === 'Результат поручения получен с сервера.' ? 'Поручение сохранено. Обновляется список черновиков.' : 'Черновик больше недоступен.'}</small>}
            {suggestion && <button className="btn primary" disabled={busy||sharedOutputBlocked(state)} onClick={()=>command(turn.query,undefined,suggestion)}>Подготовить черновик</button>}
            {form && <div><p>Поручение после уточнения: {form.query}</p><button className="btn primary" disabled={busy||sharedOutputBlocked(state)} onClick={()=>command(form.query,undefined,undefined,{id:form.id,revision:form.revision,digest:form.digest})}>Подтвердить форму и подготовить черновик</button></div>}
            {letterhead && <div><p>{letterhead.title} · {letterhead.ref}. Только разметка, данные не подтверждаются.</p><button className="btn primary" disabled={busy||sharedOutputBlocked(state)} onClick={()=>command(letterhead.query,undefined,undefined,{id:letterhead.id,revision:letterhead.revision,digest:letterhead.digest,slot:letterhead.slot,layoutOnly:true} as FormChoice)}>Использовать этот бланк (только разметка)</button></div>}
            {(!draft?.artifact.sha256 && (!!sources?.length || !!result.summary && !result.expanded || !!result.aiRoute && result.aiRoute!=='core')) && <ChatDetails result={result} sources={sources||[]} open={open}/>}
            {draft?.artifact.sha256 && result.aiRoute && result.aiRoute!=='core' && <details className="chat-details"><summary>Как обработан запрос</summary><small>{result.aiRoute==='core-fallback'?'Ядро BIS · локальная модель не дала допустимый ответ вовремя':result.aiRoute.startsWith('local')?'Локальная модель и проверяемое ядро BIS':'Внешнее подключение по явному выбору'}</small></details>}
            {result.kind==='spec' && <div className="chat-spec"><b>Позиций: {p.spec.length}</b><button className="btn" disabled={!p.spec.length||hasSharedSources(state)} onClick={()=>file('/specification','Спецификация.xlsx')}>В Excel</button></div>}
            {result.kind==='search' && <button className="btn" onClick={()=>open({type:'search',query:turn.query})}>Искать в документах</button>}
          </>}
        </div>
      </article>
    })}
  </div>
}
