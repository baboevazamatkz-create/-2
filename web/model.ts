import { createContext, useContext } from 'react'
import {
  BookOpen,
  Building2,
  Boxes,
  DraftingCompass,
  Factory,
  FileCheck2,
  Database,
  HardHat,
  Layers,
  Map,
  Network,
  Truck,
  Warehouse,
  ClipboardList,
  LandPlot,
  UsersRound,
  type LucideIcon,
} from 'lucide-react'

export const blockTypes = {
  project: ['Проект', Layers, 'blue'],
  knowledge: ['База знаний', BookOpen, 'purple'],
  organization: ['Организация', UsersRound, 'blue'],
  object: ['Объект', Building2, 'teal'],
  section: ['Участок', LandPlot, 'green'],
  part: ['Подобъект', Boxes, 'sky'],
  pto: ['Отдел ПТО', DraftingCompass, 'rose'],
  supply: ['Отдел снабжения', Warehouse, 'orange'],
} satisfies Record<string, [string, LucideIcon, string]>
export type Kind = keyof typeof blockTypes
export type Point = { id: string; x: number; y: number }
export type Block = Point & { type: Kind; kind: string; name: string; pinned: boolean }
export type Link = { from: string; to: string; relation: string; sourcePort?: string; targetPort?: string }
export const orgs: Record<string, [string, LucideIcon, string]> = {
  Заказчик: ['Заказчик', Building2, 'blue'],
  Генподрядчик: ['Генподрядчик', HardHat, 'orange'],
  Субподрядчик: ['Субподрядчик', Factory, 'teal'],
  Поставщик: ['Поставщик', Truck, 'cyan'],
  Подрядчик: ['Подрядчик', HardHat, 'orange'],
  'Технический заказчик': ['Технический заказчик', Building2, 'teal'],
  Застройщик: ['Застройщик', Building2, 'blue'],
  Инвестор: ['Инвестор', Building2, 'green'],
  Проектировщик: ['Проектировщик', Map, 'purple'],
  Технадзор: ['Технадзор', FileCheck2, 'green'],
}
export function describe(b: Block) {
  return b.type === 'organization' && Object.hasOwn(orgs, b.kind) ? orgs[b.kind] : blockTypes[b.type]
}
export const nav = {
  canvas: ['Схема проекта', Network],
  bases: ['Три базы', Database],
  orders: ['Поручения', ClipboardList],
} satisfies Record<string, [string, LucideIcon]>
export type Page = keyof typeof nav
export type Doc = {
  demoSource?: boolean
  id: string
  name: string
  status: 'confirmed' | 'review' | 'rejected'
  size: number
  ocr: boolean
  added: string
  version: number
  revision: string
  blocks: string[]
  warnings: string[]
  reviewer?: string
  readerVersion?: string
  rereadAt?: string
  previousReading?: string
  kind: string
  scope: string
  replaces?: string
}
// Warnings remain attached to the exact document revision even after factual review.
export function readingIncomplete(doc: Pick<Doc, 'warnings'>) {
  return (doc.warnings || []).some((warning) =>
    /не (?:прочитан|распознан|выполнено|завершено|найден)|не включены в поиск|неполное распознавание|прочитан частично|ограничено|прочитан[ыа]? перв|разделите документ|координаты страницы различаются|скрытый лист|пересекается с текстовым слоем/i.test(warning),
  )
}

export type Fact = {
  key: string
  value: string
  state: 'pending' | 'confirmed' | 'rejected'
  ref: string
  raw: string
}
type Item = { name: string; qty: string; unit: string }
export type ProfileRole =
  'planned' | 'actual' | 'normative' | 'contract_party' | 'contract_total' | 'organization' | 'manual'
export type ProfilePurpose = 'planned' | 'actual' | 'normative' | 'mixed' | 'general'
export type ProfileAnchorRole = 'planned' | 'actual' | 'normative'
export type FormProfile = {
  revision: string
  digest: string
  slotDigest: string
  purpose: ProfilePurpose
  anchor: { role: ProfileAnchorRole; scope: 'project' | 'knowledge'; kind: string; key: string }
  fields: Record<string, { role: ProfileRole; scope: string | null; kind: string | null }>
  slotKeys: Record<string, string>
  approved: string
}
export type Detail = Doc & {
  digest?: string
  formProfile?: FormProfile
  slots?: { id: string; raw: string; ref: string; label: string; key: string; learned?: number; plainBody?: boolean }[]
  history?: { reviewer?: string; status: string; checked?: string }[]
  uncertain?: string[]
  lines: { ref: string; text: string; cells?: { ref:string; column:number; span:number; text:string; anchor:string }[]; context?: { ref:string; text:string; relation:string }[] }[]
  facts: Fact[]
  items: (Item & { ref: string })[]
}
export type Source = { doc: string; name: string; ref: string; version: number; revision?: string; provisional?: boolean; warning?: string; visualInspection?: boolean; sourceStatus?: 'review' | 'confirmed' }
export type Result = Source & { text: string }
type Value = Source & {
  id: string
  value: string
  original?: boolean
  confidence?: string
  confirmed?: string
  validFrom?: string
  validTo?: string
}
export type Order = {
  type: 'custom' | 'offer' | 'letter' | 'act' | 'aosr' | 'delay' | 'correspondence'
  partial?: boolean
  correspondenceText?: string
  templateRevision?: string
  authority?: string
  organization?: string
  query: string
  template: string
  record: string
  block: string
  selections: Record<string, string>
}
type Named = { id: string; name: string }
export type FormFieldHint = {
  field: string; canonical: string | null; label: string;
  labelCoordinate: { ref: string }; valueCoordinate: { ref: string };
  placement: string; participantRoles: string[]; sourceRole: string; confidence: string;
  choices: { id: string; key: string; participant: string | null; sourceRole: string }[];
}
type PreliminaryParty = Source & {key: string; value: string; formalRole: string; ownParty: boolean; inCell?: boolean}
type PlannedValue = { key: string; value: string; basisType: 'request' | 'plan' | 'execution-advisory'; sourceType?: 'cover' | 'contract' | 'execution'; partialAddress?: boolean; diagramRole?: string; formalRole?: string; doc: string; name: string; ref: string }
export type DraftField = {key:string; label:string; canonical:string; number:number; filled:boolean; manual:boolean}
export type Draft = Order & {
  chatFields?: DraftField[]
  blankFields?: DraftField[]
  manualInput?: boolean
  formFieldMap?: FormFieldHint[]
  autoDraft?: {method: string; provenance?: string; edited?: boolean; neutral?: boolean; literal?: boolean; grounded?: boolean; omittedTerms?: string[]; sources: {doc: string; name: string; location: string}[]} | null
  autoDraftInvalid?: boolean
  requirements: (Source & { value: string })[]
  conflicts: string[]
  warnings: string[]
  blocked: boolean
  stage: 'paused' | 'blocked' | 'review' | 'verified' | 'failed'
  failure?: string
  activeCompany: string
  authorityOptions: {
    id: string
    doc: string
    name: string
    position: string
    permit: string
    person: string
  }[]
  activeAuthority: string
  preferences: Partial<Record<'authority' | 'template', { value: string; revision: string }>>
  plan: string[]
  artifact: { sha256?: string; size?: number }
  events?: { time: string; action: string; detail: string }[]
  pending?: (Named & { keys: string[] })[]
  provisionalSuggestions?: Record<string, Source & { value: string }>
  mappedProvisionalSuggestions?: Record<string, Source & { value: string; inCell?: boolean }>
  letterAddressee?: { formalRole?: string; relative?: boolean; warning?: string; requisites?: Source & { wordAddress?: string; proof: { fields: Record<string, { value: string; bbox: number[]; side: string }> } }; ownImageProof?: Source & { proof: { short: string; full: string } }; provisional?: Source & { value: string; formalRole: string; relative?: boolean } }
  letterExecutive?: { provisional?: Source & { value: string; inCell?: boolean; ownIdentity?: { method: string } }; warning?: string }
  mappedParticipants?: {context?: PreliminaryParty[]; slots?: Record<string, PreliminaryParty>; own?: Source & {short: string}; appendix?: string[]}
  mappedPlan?: {context?: PlannedValue[]; slots?: Record<string, PlannedValue>}
  id: string
  body: string
  created: string
  title: string
  templates: (Named & { revision?: string })[]
  activeRecord: string
  activeBlock: string
  activeTemplate: string
  records: { id: string; label: string }[]
  fields: Record<string, Value | null>
  values: Record<string, Value[]>
}
export type Project = {
  sample?: string
  own?: string
  vectors?: Record<string, number>
  id: string
  version: number
  blocks: Block[]
  links: Link[]
  docs: Doc[]
  drafts: Draft[]
  activeTask?: string
  journey?: { query: string; intent: string; time: string; task?: string; method: string; ms: number }[]
  spec: (Item & { sources: (Source & { qty: string })[] })[]
}
export type FormChoice = { id: string; revision: string; digest: string }
export type Outcome = {
  draftContext?: string | null
  artifactSha?: string | null
  aiRoute?: string
  aiModel?: string|null
  context?: string | null
  summary?: string | null
  expanded?: boolean
  formSuggestion?: (FormChoice & { title: string; query: string }) | null
  kind: 'draft' | 'answer' | 'download' | 'search' | 'spec' | 'package' | 'clarify'
  intent: string
  draft?: string
  focus?: { doc: string; ref: string; field: string }
  answer: string
  sources: Source[]
  method: string
}
export type Organization = { id: string; name: string; version: number; created: string }
export type OrganizationBinding = {
  block: string
  organization: string
  role: string
  name: string
  organizationVersion: number
}
export type SharedRevision = {
  id: string
  library: string
  scope: 'knowledge' | 'organization'
  organization: string | null
  name: string
  kind: string
  digest: string
  size: number
  sourceProject: string
  sourceDoc: string
  sourceRevision: string
  created: string
  available: boolean
  revoked: boolean
}
export type SharedSource =
  | { id: string; block: string; available: false }
  | (Omit<SharedRevision, 'created' | 'revoked' | 'available'> & {
      available: true
      shared: true
      status: 'confirmed'
      revision: string
      libraryRevision: string
      vectors?: number
      indexMode?: 'hybrid' | 'lexical'
      version: number
      blocks: string[]
    })
export type SharedDetail = Detail & {
  shared: true
  digest: string
  libraryRevision: string
  sourceProject: string
  sourceDoc: string
  sourceRevision: string
}
export type State = {
  result?: Outcome
  kinds: Record<string, string>
  scopes: Record<string, string>
  project: Project
  projects: Named[]
  organizationBindings?: OrganizationBinding[]
  sharedSources?: SharedSource[]
  sharedReadOnly?: boolean
  sharedArtifacts?: boolean
  sharedIndex?: boolean
  localPlannerAvailable?: boolean
  localChatModel?: string
  localPlannerEnabled?: boolean
  localExcerptEnabled?: boolean
  localAIManaged?: boolean
  voiceAvailable?: boolean
  ocrAvailable?: boolean
  role: string
  canPreview: boolean
  semantic: boolean
  connected: boolean
  roles: string[]
  keys: string[]
  external?: {operation:string;status:string;queryOnly:boolean}
  uploaded?: string
  duplicate?: boolean
}
export const hasSharedSources = (state: State) =>
  Boolean(state.sharedReadOnly || state.sharedArtifacts || state.sharedSources?.length)
export const sharedOutputBlocked = (state: State) =>
  state.sharedReadOnly === true ||
  Boolean(state.sharedSources?.some((source) => !source.available)) ||
  (hasSharedSources(state) && state.sharedArtifacts !== true)
export type Layer = {
  type:
    | 'organization-registry'
    | 'form-profile'
    | 'shared-library'
    | 'collaboration'
    | 'setup'
    | 'projects'
    | 'create'
    | 'roles'
    | 'add'
    | 'upload'
    | 'block'
    | 'edit'
    | 'document'
    | 'draft'
    | 'sheets'
    | 'answer'
    | 'search'
    | 'link'
    | 'integrations'
  id?: string
  scope?: string
  kind?: Kind
  organizationRole?: string
  query?: string
  outcome?: Outcome
  field?: string
  ref?: string
  editDocument?: boolean
}
export type UploadJob = {
  id: number
  name: string
  project: string
  projectName: string
  block: string
  blockName: string
  scope: string
  status: 'queued' | 'processing' | 'done' | 'failed'
  doc?: string
  duplicate?: boolean
  phase?: 'sending' | 'reading'
  transferred?: number
  processed?: number
  total?: number
  error?: string
}
export type ChatTurn = { id: string; query: string; result?: Outcome; pending?: boolean; error?: string; notice?: string }
export type Context = {
  chat: ChatTurn[]
  chatBusy: boolean
  chatText: string
  setChatText: (value: string | ((previous: string) => string)) => void
  state: State
  p: Project
  base: string
  page: Page
  go: (page: Page) => void
  open: (l: Layer) => void
  close: () => void
  tell: (text: string) => void
  busy: boolean
  save: (path: string, data?: unknown, method?: string, onError?: (message: string) => void, background?: boolean) => Promise<State | undefined>
  file: (path: string, name: string) => Promise<boolean>
  command: (query: string, task?: string, proposal?: string, formChoice?: FormChoice, stayInDraft?: boolean, externalChannel?: string) => Promise<void>
  chooseDraftForm: (draftId: string, templateId: string) => Promise<void>
  connected: (v: boolean) => void
  uploads: UploadJob[]
  enqueueUploads: (files: File[], block: string, scope: string) => boolean
  dismissFailedUpload: (id: number) => void
}
export const AppContext = createContext<Context>(null!)
export const useApp = () => useContext(AppContext)
export const fmt = (s: string) =>
  new Date(s).toLocaleDateString('ru', { day: 'numeric', month: 'short', year: 'numeric' })
export function count(n: number) {
  return (
    n +
    ' ' +
    (n % 100 >= 11 && n % 100 <= 14
      ? 'документов'
      : n % 10 === 1
        ? 'документ'
        : n % 10 > 1 && n % 10 < 5
          ? 'документа'
          : 'документов')
  )
}
export function layout(blocks: Block[]): Point[] {
  const n = Math.ceil((blocks.length - 1) / 2)
  return blocks.map(({ id }, i) =>
    i === 0
      ? { id, x: 0, y: 0 }
      : {
          id,
          x: i <= n ? -360 : 390,
          y: 54 + 174 * (((i - 1) % n) - ((i <= n ? n : blocks.length - 1 - n) - 1) / 2),
        },
  )
}

export const labMode = Boolean(document.querySelector('meta[name=bis-lab]'))
export const acceptance = !!document.querySelector('meta[name="bis-acceptance"]')
export const accountMode = Boolean(document.querySelector('meta[name=bis-account]'))
const auth = accountMode
  ? 'stroysvod.account.v1'
  : acceptance
    ? 'stroysvod.acceptance.v1'
    : labMode
      ? 'stroysvod.bis2.lab'
      : 'stroysvod.session'
const authStore = accountMode ? sessionStorage : localStorage
export const sessionKey = () => authStore.getItem(auth)
export const accountSession = () => accountMode && Boolean(authStore.getItem(auth))
function clearChatHistory() {
  try {
    sessionStorage.removeItem('bis.chat.v1')
    sessionStorage.removeItem('bis.chat.v2')
    if (!accountMode) localStorage.removeItem('bis.chat.v2')
  } catch { /* storage unavailable */ }
}
export function clearAccountSession() {
  if (accountMode) {
    authStore.removeItem(auth)
    clearChatHistory()
  }
}
export async function loginAccount(username: string, password: string): Promise<State> {
  if (!accountMode) throw new Error('Режим аккаунтов не включён')
  const { token, expires, ...state } = await request('/auth/login', 'POST', { username, password })
  if (typeof token !== 'string' || !expires) throw new Error('Не удалось получить сессию')
  clearChatHistory()
  authStore.setItem(auth, token)
  return state
}
export async function request(path: string, method = 'GET', data?: unknown, binary = false, timeoutMs?: number) {
  const token = authStore.getItem(auth)
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = 'Bearer ' + token
  if (data && !(data instanceof FormData)) headers['Content-Type'] = 'application/json'
  // A vanished connection must not leave an assistant turn pending forever.
  // Aborting the browser request does not guarantee server cancellation.
  const commandRequest = method === 'POST' && /\/(?:integrations\/)?command$/.test(path)
  const receiptRequest = method === 'GET' && /\/command-result\//.test(path)
  const controller = commandRequest || receiptRequest || timeoutMs !== undefined ? new AbortController() : undefined
  const deadline = controller ? window.setTimeout(() => controller.abort(), timeoutMs ?? (receiptRequest ? 5_000 : 180_000)) : undefined
  try {
  const res = await fetch('/api' + path, {
    method,
    headers,
    body: data instanceof FormData ? data : JSON.stringify(data),
    ...(controller ? {signal:controller.signal} : {}),
  })
  if (!res.ok) {
    if (res.status === 401 && authStore.getItem(auth) === token) {
      authStore.removeItem(auth)
      clearChatHistory()
      if (accountMode && path !== '/auth/login') window.dispatchEvent(new Event('bis-auth-expired'))
    }
    const body = await res.json().catch(() => null)
    throw new Error(body?.detail || 'Не удалось выполнить запрос')
  }
  return await (binary ? res.blob() : res.json())
  } catch (error) {
    if ((receiptRequest || timeoutMs !== undefined) && controller?.signal.aborted)
      throw new Error('Сервер пока не ответил на проверку поручения.')
    if (controller?.signal.aborted)
      throw new Error('Ответ не получен за 3 минуты. Проверьте список поручений: сервер мог завершить работу. Не отправляйте поручение повторно вслепую.')
    throw error
  } finally {
    if (deadline !== undefined) window.clearTimeout(deadline)
  }
}
// XMLHttpRequest is used specifically for the file transfer, because fetch
// does not expose browser upload-byte progress. Server processing is separate.
export function uploadRequest(path: string, data: FormData, onProgress: (percent: number) => void): Promise<State> {
  const token = authStore.getItem(auth)
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api' + path)
    if (token) xhr.setRequestHeader('Authorization', 'Bearer ' + token)
    xhr.responseType = 'json'
    xhr.upload.addEventListener('progress', e => {
      if (e.lengthComputable && e.total > 0)
        onProgress(Math.min(99, Math.floor(e.loaded / e.total * 100)))
    })
    xhr.upload.addEventListener('load', () => onProgress(100))
    xhr.addEventListener('load', () => {
      if (xhr.status >= 200 && xhr.status < 300 && xhr.response) {
        resolve(xhr.response as State)
        return
      }
      if (xhr.status === 401 && authStore.getItem(auth) === token) {
        authStore.removeItem(auth)
        clearChatHistory()
        if (accountMode) window.dispatchEvent(new Event('bis-auth-expired'))
      }
      const detail = xhr.response?.detail
      reject(new Error(typeof detail === 'string' ? detail : 'Не удалось выполнить запрос'))
    })
    xhr.addEventListener('error', () => reject(new Error('Не удалось соединиться с сервером')))
    xhr.addEventListener('abort', () => reject(new Error('Загрузка прервана')))
    xhr.send(data)
  })
}
export async function start(): Promise<State> {
  if (authStore.getItem(auth)) return request('/workspace')
  if (accountMode) throw new Error('Войдите в аккаунт')
  const { token, ...state } = await request('/session', 'POST')
  clearChatHistory()
  authStore.setItem(auth, token)
  return state
}
export function download(blob: Blob, name: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 5000)
}
