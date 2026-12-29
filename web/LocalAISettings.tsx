import { useApp } from './model'

export function LocalAISettings() {
  const { state } = useApp()
  const modelReady=Boolean(state.localPlannerAvailable)
  const active=modelReady&&Boolean(state.localPlannerEnabled)
  const components=[
    {name:'Qwen3-4B',purpose:'Понимание поручений и создание текста',ready:active,status:modelReady?(active?'Активна':'Не активирована'):'Не установлена'},
    {name:'Локальный контекст',purpose:'Подбор подтверждённых выдержек из документов',ready:modelReady&&Boolean(state.localExcerptEnabled),status:modelReady?(state.localExcerptEnabled?'Активен':'Не активирован'):'Недоступен без Qwen'},
    {name:'multilingual-e5-small',purpose:'Смысловой поиск по документам',ready:state.semantic,status:state.semantic?'Активна':'Текстовый поиск'},
    {name:'Vosk small-ru-0.22',purpose:'Распознавание речи',ready:Boolean(state.voiceAvailable),status:state.voiceAvailable?'Установлена':'Не установлена'},
    {name:'Tesseract OCR',purpose:'Распознавание сканов и изображений',ready:Boolean(state.ocrAvailable),status:state.ocrAvailable?'Установлен':'Не установлен'},
  ]
  return <div className="local-ai-overview">
    {components.map(item=><div className="local-ai-row" key={item.name}><span className={'ai-status-dot '+(item.ready?'ready':'')}/><div><b>{item.name}</b><small>{item.purpose}</small></div><span className={'status '+(item.ready?'confirmed':'review')}>{item.status}</span></div>)}
  </div>
}
