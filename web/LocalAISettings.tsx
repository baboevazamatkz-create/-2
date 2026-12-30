import { useApp } from './model'

export function LocalAISettings() {
  const { state } = useApp()
  const modelReady=Boolean(state.localPlannerAvailable)
  const active=modelReady&&Boolean(state.localPlannerEnabled)
  const components=[
    {name:state.localChatModel||'Qwen3-4B',purpose:'Понимание свободных формулировок и уточнений; точные запросы исполняются быстрым подтверждаемым ядром',ready:active,status:modelReady?(active?'Активна':'Не активирована'):'Не установлена'},
    ...(state.localChatModel?.includes('1.7B')?[{name:'Qwen3-4B',purpose:'Подбор форм, выдержок и создание сложных черновиков',ready:active,status:active?'Активна':'Не активирована'}]:[]),
    {name:'Локальный контекст',purpose:'Подбор подтверждённых выдержек из документов',ready:modelReady&&Boolean(state.localExcerptEnabled),status:modelReady?(state.localExcerptEnabled?'Активен':'Не активирован'):'Недоступен без Qwen'},
    {name:'multilingual-e5-small',purpose:'Смысловой поиск по документам',ready:state.semantic,status:state.semantic?'Активна':'Текстовый поиск'},
    {name:'Vosk small-ru-0.22',purpose:'Распознавание речи',ready:Boolean(state.voiceAvailable),status:state.voiceAvailable?'Установлена':'Не установлена'},
    {name:'Tesseract OCR',purpose:'Распознавание сканов и изображений',ready:Boolean(state.ocrAvailable),status:state.ocrAvailable?'Установлен':'Не установлен'},
  ]
  return <div className="local-ai-overview">
    {components.map(item=><div className="local-ai-row" key={item.name}><span className={'ai-status-dot '+(item.ready?'ready':'')}/><div><b>{item.name}</b><small>{item.purpose}</small></div><span className={'status '+(item.ready?'confirmed':'review')}>{item.status}</span></div>)}
    <div className="local-ai-row"><div><b>Приоритет: локальная модель</b><small>Автоматическая передача запросов внешнему API отключена. Проверенные факты и реквизиты извлекает ядро, модель помогает интерпретировать запрос и выбирает изложение без изменения данных.</small></div></div>
  </div>
}
