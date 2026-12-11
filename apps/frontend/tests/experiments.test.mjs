import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  canPromote,
  changeSummary,
  createExperimentPayload,
  experimentListParams,
  ratingPayload,
  readExperimentDetail,
  readExperimentPage,
  trialPayload,
} from '../src/features/experiments/api/experimentsProtocol.ts'
import { requestErrorMessage } from '../src/shared/api/apiResponse.ts'

const envelope = (data) => ({ ok: true, request_id: 'req_exp', data, error: null })
const failure = {
  ok: false,
  request_id: 'req_exp',
  data: null,
  error: { code: 'EXPERIMENT_NOT_TASTY', message: 'internal wording is never shown' },
}
// 对齐 app/experiments/schemas.py 的 ExperimentSummary。
const summary = (overrides = {}) => ({
  experiment_ref: 'experiment_1',
  state: 'tried',
  title: '少盐番茄炒蛋',
  version: 3,
  recipe_id: 'recipe_1',
  result_ref: 'result_1',
  trial_count: 1,
  latest_rating: { rating_ref: 'rating_1', version: 3, score: 4, tasty: true, comment: null, created_at: '2026-12-11T03:00:00Z' },
  created_at: '2026-12-11T01:00:00Z',
  updated_at: '2026-12-11T02:00:00Z',
  ...overrides,
})

test('experiment pages keep the server total and reject unknown states', () => {
  const page = readExperimentPage(
    envelope({ items: [summary(), summary({ experiment_ref: 'experiment_2', title: null, recipe_id: null, latest_rating: null, trial_count: 0, state: 'saved' })], total: 7 }),
  )
  assert.equal(page.total, 7)
  assert.equal(page.items[0].experiment_ref, 'experiment_1')
  assert.equal(page.items[0].trial_count, 1)
  assert.equal(page.items[0].latest_rating.score, 4)
  // 提案选项没有标题时是 null，不是空串。
  assert.equal(page.items[1].title, null)
  assert.equal(page.items[1].recipe_id, null)
  assert.equal(page.items[1].latest_rating, null)
  assert.throws(() => readExperimentPage(envelope({ items: [summary({ state: 'cooked' })], total: 1 })))
  assert.throws(() => readExperimentPage(envelope({ items: [summary()] })))
  assert.throws(() => readExperimentPage(failure), /API_RESPONSE_FAILED/)
})

test('experiment detail keeps trials, ratings and the untouched payload', () => {
  const payload = { option_id: 'option_1', option: { title: '少盐番茄炒蛋' } }
  const detail = readExperimentDetail(
    envelope({
      ...summary(),
      trials: [
        { trial_ref: 'trial_1', version: 3, made_at: '2026-12-11T00:00:00', changes: [{ field: '盐', from: '2g', to: '1g' }, { field: '油', from: 2, to: null }], note: '偏淡', created_at: '2026-12-11T02:00:00Z' },
        { trial_ref: 'trial_2', version: 3, made_at: '2026-12-12T00:00:00', changes: [], note: null, created_at: '2026-12-12T02:00:00Z' },
      ],
      ratings: [
        { rating_ref: 'rating_0', version: 3, score: 5, tasty: null, comment: null, created_at: '2026-12-11T03:00:00Z' },
        { rating_ref: 'rating_1', version: 3, score: 2, tasty: false, comment: '太咸', created_at: '2026-12-11T04:00:00Z' },
      ],
      payload,
    }),
  )
  assert.equal(detail.trials.length, 2)
  assert.deepEqual(detail.trials[1].changes, [])
  // 改动值允许是非字符串，页面只做展示。
  assert.equal(detail.trials[0].changes[1].from, 2)
  assert.equal(detail.trials[0].note, '偏淡')
  // “一般”落成显式 null，不能当成好吃。
  assert.equal(detail.ratings[0].tasty, null)
  assert.equal(detail.ratings[1].tasty, false)
  assert.deepEqual(detail.payload, payload)
  assert.throws(() =>
    readExperimentDetail(envelope({ ...summary(), trials: [], ratings: [], payload: {}, version: -1 })),
  )
})

test('trial payload allows an empty change list and never sends blank rows', () => {
  // 只记录“今天试做过”：不带 changes、不带空 note。
  assert.deepEqual(trialPayload({ made_at: ' 2026-12-11 ', changes: [], note: '   ' }), {
    made_at: '2026-12-11',
  })
  const withChanges = trialPayload({
    made_at: '2026-12-11',
    changes: [
      { field: ' 盐 ', from: '2g', to: ' 1g ' },
      { field: '', from: '2g', to: '1g' },
      { field: '油', from: '', to: '' },
    ],
    note: '少放了盐',
  })
  assert.deepEqual(withChanges.changes, [
    { field: '盐', from: '2g', to: '1g' },
    { field: '油', from: null, to: null },
  ])
  assert.equal(withChanges.note, '少放了盐')
  assert.equal('changes' in trialPayload({ made_at: '2026-12-11', changes: [] }), false)
})

test('rating payload maps the three taste choices to true / null / false', () => {
  assert.equal(ratingPayload({ score: 4, tasty: true }).tasty, true)
  assert.equal(ratingPayload({ score: 4, tasty: null }).tasty, null)
  const notTasty = ratingPayload({ score: 2, tasty: false, comment: ' 太咸 ' })
  assert.deepEqual(notTasty, { score: 2, tasty: false, comment: '太咸' })
  assert.equal('comment' in ratingPayload({ score: 3, tasty: null, comment: '  ' }), false)
})

test('create payload omits a blank option id', () => {
  assert.deepEqual(createExperimentPayload({ result_ref: ' result_1 ' }), {
    result_ref: 'result_1',
  })
  assert.deepEqual(createExperimentPayload({ result_ref: 'result_1', option_id: ' option_1 ' }), {
    result_ref: 'result_1',
    option_id: 'option_1',
  })
})

test('promote needs an explicitly tasty current version', () => {
  assert.equal(canPromote(summary()), true)
  // 还没有评分：保留按钮，让后端 409 EXPERIMENT_NOT_TASTY 说明缺什么。
  assert.equal(canPromote(summary({ latest_rating: null, state: 'saved' })), true)
  assert.equal(canPromote(summary({ latest_rating: { score: 5, tasty: true } })), true)
  assert.equal(canPromote(summary({ latest_rating: { score: 2, tasty: false } })), false)
  // “一般”（tasty=null）同样不满足后端的明确好吃条件。
  assert.equal(canPromote(summary({ latest_rating: { score: 3, tasty: null } })), false)
  assert.equal(canPromote(summary({ state: 'promoted' })), false)
  assert.equal(canPromote(summary({ state: 'discarded' })), false)
})

test('list params only send the state that was asked for', () => {
  assert.deepEqual(experimentListParams({}), { limit: 20, offset: 0 })
  assert.deepEqual(experimentListParams({ state: 'all', limit: 5 }), { limit: 5, offset: 0 })
  assert.deepEqual(experimentListParams({ state: 'rated', offset: 20 }), {
    limit: 20,
    offset: 20,
    state: 'rated',
  })
})

test('trial change wording never invents a missing value', () => {
  assert.equal(changeSummary({ field: '盐', from: '2g', to: '1g' }), '盐：2g → 1g')
  assert.equal(changeSummary({ field: '糖', from: null, to: undefined }), '糖：未记录 → 未记录')
  assert.equal(changeSummary({ field: '油', from: 2, to: 1 }), '油：2 → 1')
})

test('experiment 409 codes are explained in Chinese instead of swallowed', () => {
  const conflict = (code) => ({
    isAxiosError: true,
    response: {
      status: 409,
      data: { ok: false, request_id: 'req_exp', data: null, error: { code, message: 'raw' } },
    },
  })
  assert.equal(
    requestErrorMessage(conflict('EXPERIMENT_NOT_TASTY')),
    '这次实验没有被评为“好吃”，暂时不能转为历史菜谱。',
  )
  assert.equal(
    requestErrorMessage(conflict('EXPERIMENT_NOT_TRIED')),
    '这次实验还没有试做记录，请先记录一次试做。',
  )
  assert.equal(
    requestErrorMessage(conflict('EXPERIMENT_SOURCE_INVALID')),
    '只有已通过复核的用餐提案才能建立实验配方。',
  )
})
