import { useEffect, useRef, useState } from 'react'
import { request, useApp, type Detail } from './model'

type Cell = { ref: string; row: number; column: number; bbox: number[]; text: string;
  confidence: number | null; status: 'unverified'; warning: string; second_reading?: string }
type OCRWord = { text: string; bbox: number[]; confidence: number; second_reading?: string; warning?: string }
type OCRRow = { ref: string; bbox: number[]; text: string; confidence: number; warning: string; words: OCRWord[] }
type NumericCheck = { id: string; row_ref: string; text: string; bbox: number[]; warning: string; readings: {text:string; confidence:number | null; psm:number; render_scale:number; crop_bbox:number[]}[] }
type Reading = { page: number; revision: string; source_sha256: string; status: 'unverified'; warnings: string[]; numeric_checks?: { words: NumericCheck[] };
  tables: { ref: string; bbox: number[]; cells: Cell[]; preview_png?: string; mode?: 'closed' | 'region'; detected_type?: 'table-like' | 'unclassified'; rows?: OCRRow[]; alternate_rows?: OCRRow[]; alternate_warning?: string }[] }

// Optional read-only page inspection, not a second review/confirmation flow.
export function VisualTables({doc, active}: {doc: Detail; active: string}) {
  const { base } = useApp()
  const selected = active.match(/^Стр\. (\d+)/)?.[1] || '1'
  const [page, setPage] = useState(selected)
  const [reading, setReading] = useState<Reading>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const requestId = useRef(0)
  useEffect(() => {
    setPage(selected); setReading(undefined); setError(''); setBusy(false)
    return () => { requestId.current++ }
  }, [base, doc.id, doc.revision, selected])
  const inspect = async () => {
    if (busy || !/^\d+$/.test(page) || Number(page) < 1 || Number(page) > 300) return
    const seq = ++requestId.current
    setBusy(true); setReading(undefined); setError('')
    try {
      const result: Reading = await request(base+'/docs/'+doc.id+'/visual-tables/'+Number(page)+'?revision='+encodeURIComponent(doc.revision))
      if (seq !== requestId.current) return
      if (result.revision !== doc.revision || result.source_sha256 !== doc.digest || result.page !== Number(page) || result.status !== 'unverified')
        throw new Error('Источник изменился, откройте его снова.')
      setReading(result)
    } catch (e) { if (seq === requestId.current) setError((e as Error).message) }
    finally { if (seq === requestId.current) setBusy(false) }
  }
  return <details className="map-panel visual-tables">
    <summary>Прочитать таблицы на странице PDF</summary>
    <p>Чтение увеличенных ячеек оригинала. Результат не подтверждается и не записывается в смету или акты.</p>
    <label>Физическая страница <input type="number" aria-label="Страница для чтения таблиц" min={1} max={300}
      value={page} disabled={busy} onChange={e=>{setPage(e.target.value);setReading(undefined);setError('')}} /></label>
    <button type="button" className="btn" disabled={busy || !/^\d+$/.test(page) || Number(page)<1 || Number(page)>300}
      onClick={inspect}>{busy?'Распознавание ячеек…':'Прочитать таблицы'}</button>
    {error && <p role="alert">{error}</p>}
    {reading && <div className="stack">
      <b className="orange">НЕ ПРОВЕРЕНО · стр. {reading.page}</b>
      {reading.warnings.map((w,i)=><small key={i}>{w}</small>)}
      {!!reading.numeric_checks?.words.length && <details className="map-panel" open><summary>Независимая повторная сверка числовых слов</summary><p>Все варианты OCR сохранены. Число не выбирается автоматически.</p>{reading.numeric_checks.words.map(w=><div key={w.id}><small>{w.row_ref}</small><p>Исходное OCR: «{w.text}»</p>{w.readings.map((r,i)=><small key={i}>Режим {r.psm}, масштаб {r.render_scale}: «{r.text || 'не прочитано'}» {r.confidence!==null?'('+r.confidence+'%)':''}</small>)}<small className="orange">{w.warning}</small></div>)}</details>}
      {reading.tables.map(t=><section key={t.ref}>
        <h4>{t.ref}</h4><small>Область оригинала (координаты слева сверху): {t.bbox.join(', ')}</small>
        {t.preview_png && <details><summary>Увеличенный фрагмент оригинала</summary>
          <div style={{overflow:'auto',maxHeight:'50vh'}}><img style={{maxWidth:'none'}} src={'data:image/png;base64,'+t.preview_png} alt={t.ref+' · графический фрагмент оригинала'} /></div>
        </details>}
        {t.mode === 'closed' && t.detected_type === 'unclassified' && <small>Назначение замкнутой сетки не установлено; не считать спецификацией.</small>}
        {t.mode === 'region' && <div className="notice"><b>{t.detected_type==='unclassified'?'Неклассифицированная сетка':'Возможная таблица'}</b><p>Границы ячеек неоднозначны. Ниже только OCR-строки из увеличенной области; столбцы и объёмы не установлены.</p></div>}
        {t.rows?.map(r=><div key={r.ref} className="map-panel"><small>{r.ref}</small><p>{r.text}</p><small>{r.warning}</small>{r.words.filter(w=>w.warning).map((w,i)=><small className="orange" key={i}> «{w.text}»{w.second_reading!==undefined?' / '+(w.second_reading||'не прочитано'):''}: {w.warning}</small>)}</div>)}
        {!!t.alternate_rows?.length && <details className="map-panel"><summary>Независимое повторное OCR области</summary><small>{t.alternate_warning}</small>{t.alternate_rows.map(r=><div key={r.ref}><small>{r.ref}</small><p>{r.text}</p><small>{r.warning}</small></div>)}</details>}
        {[...new Set(t.cells.map(c=>c.row))].map(row=><div key={row} className="extracted-row" aria-label={'Визуальная строка '+row}>
          {t.cells.filter(c=>c.row===row).map(c=><span key={c.ref} style={{flexGrow:c.bbox[2]-c.bbox[0],flexBasis:0,overflowWrap:'anywhere'}} title={c.ref}>
            {c.text || '—'}
            {c.second_reading !== undefined && c.second_reading !== c.text && <small className="orange"> Повтор: {c.second_reading || 'не прочитано'}</small>}
            {c.warning && <small>{c.warning}</small>}
          </span>)}
        </div>)}
      </section>)}
    </div>}
  </details>
}
