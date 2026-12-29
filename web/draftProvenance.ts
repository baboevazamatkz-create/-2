// The server derives this category from the validated drafting method.
// The method fallback supports an already-open UI against an older API.
type DraftOrigin = {
  method: string
  provenance?: string
  edited?: boolean
  neutral?: boolean
  literal?: boolean
  grounded?: boolean
}

const notices: Readonly<Record<string, string>> = {
  edited: 'Текст изменён пользователем после автоматического составления.',
  neutral: 'Нейтральный черновик составлен по точной теме, без утверждения фактов.',
  literal: 'Черновик составлен из дословной просьбы пользователя, без подстановки фактов.',
  grounded: 'Черновик составлен из точных просьб и найденных выдержек. Применимость оснований требует сверки.',
  local_model: 'Локальная модель предложила формулировку черновика. Факты не подтверждены.',
  external_model: 'Внешняя модель предложила формулировку, проверенную ядром. Факты не подтверждены.',
  automatic: 'Черновик составлен автоматически. Факты не подтверждены.',
  user: 'Текст предоставлен пользователем. Факты не подтверждены.',
}

function legacyOrigin(meta: DraftOrigin): string {
  if (meta.method === 'Внешняя модель · проверенная формулировка запроса') return 'external_model'
  if (meta.method === 'Локальная Qwen3-4B · автоматически составленный черновик'
      || meta.method === 'Локальная Qwen3-4B · структура просьб и точные выдержки') return 'local_model'
  if (meta.neutral) return 'neutral'
  if (meta.literal) return 'literal'
  if (meta.grounded) return 'grounded'
  return 'automatic'
}

export function draftProvenanceNotice(meta: DraftOrigin): string {
  const origin = meta.edited ? 'edited' : meta.provenance || legacyOrigin(meta)
  return Object.hasOwn(notices, origin) ? notices[origin] : notices.automatic
}
