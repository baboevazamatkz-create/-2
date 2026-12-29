import { useApp } from './model'

export function LocalAISettings() {
  const { state, p, save, busy } = useApp()
  return <div className="stack local-ai-settings">
    <h3>Локальный искусственный интеллект</h3>
    <p>Настройки действуют только для текущего проекта. Обработка на этом компьютере, без отправки документов во внешние сервисы.</p>
        <section className="base-card stack">
          <b>Локальное понимание поручений</b>
          <small>{state.localPlannerEnabled
            ? state.localPlannerAvailable ? 'Qwen3 распознаёт незнакомые формулировки и составляет черновики писем по поручению. Сведения проверяются по подтверждённым документам; отправка не выполняется.' : 'Модель была включена, но файлы сейчас недоступны. Работают ограниченные правила.'
            : 'Сейчас помощник использует проверяемые правила. Локальный языковой разбор можно включить отдельно.'}</small>
          {(state.localPlannerAvailable || state.localPlannerEnabled)
            ? <button className="btn" disabled={busy} aria-pressed={Boolean(state.localPlannerEnabled)} onClick={() =>
                save('/local-planner', { enabled: !state.localPlannerEnabled, version: p.version })}>
                {state.localPlannerEnabled ? 'Отключить локальную модель' : 'Включить локальную модель'}
              </button>
            : <small>Опциональная модель не установлена. На Windows запустите START-BIS-AI.cmd (бесплатная локальная модель), затем включите её для проекта. Доступны текстовые правила и E5.</small>}
          <small>Модель работает без сети. Она получает текст поручения и заголовки утверждённых форм; выдержки из документов доступны только с отдельного разрешения ниже.</small>
        </section>
        <section className="base-card stack">
          <b>Локальный смысловой подбор выдержек</b>
          <small>Отдельное разрешение для этого проекта: для поиска или черновика письма локальная Qwen может получить короткие проверяемые цитаты из доступных подтверждённых TXT и поддерживаемых видимых фрагментов DOCX/PDF. Никакой внешней передачи. Выдержка — только основание для сверки, не установленный факт.</small>
          {(state.localPlannerAvailable || state.localExcerptEnabled) && (
            <button className="btn" disabled={busy} aria-pressed={Boolean(state.localExcerptEnabled)} onClick={() =>
              save('/local-excerpts', { enabled: !state.localExcerptEnabled, version: p.version })}>
              {state.localExcerptEnabled ? 'Отключить подбор выдержек' : 'Разрешить локальной модели читать выдержки'}
            </button>
          )}
        </section>
  </div>
}
