import assert from 'node:assert/strict'
import { draftProvenanceNotice } from '../web/draftProvenance.ts'

const method = 'Внешняя модель · проверенная формулировка запроса'
assert.match(draftProvenanceNotice({method, provenance: 'external_model'}), /Внешняя модель/)
assert.match(draftProvenanceNotice({method}), /Внешняя модель/)
assert.doesNotMatch(draftProvenanceNotice({method, provenance: 'external_model'}), /Локальная/)
assert.match(draftProvenanceNotice({method, provenance: 'edited', edited: true}), /изменён пользователем/)
assert.doesNotMatch(draftProvenanceNotice({method, provenance: 'edited', edited: true}), /модель/)
assert.match(draftProvenanceNotice({method: 'Локальная Qwen3-4B · автоматически составленный черновик', provenance: 'local_model'}), /Локальная модель/)
for (const provenance of ['grounded', 'literal', 'neutral', 'automatic', 'user', 'unrecognized']) {
  assert.doesNotMatch(draftProvenanceNotice({method: 'unknown', provenance}), /[Вв]нешняя модель|[Лл]окальная модель/)
}
console.log('12 provenance notice checks passed')
