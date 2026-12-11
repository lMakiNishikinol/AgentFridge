import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  experimentListParams,
  experimentPageSize,
  mergeExperimentPages,
  nextExperimentOffset,
  readExperimentDetail,
  readExperimentPage,
  readExperimentPrefill,
  readExperimentPromotion,
} from '../src/features/experiments/api/experimentsProtocol.ts'

const envelope = (data) => ({ ok: true, request_id: 'req_page', data, error: null })

// 对齐 app/experiments/schemas.py 的 ExperimentSummary。
const summary = (ref, overrides = {}) => ({
  experiment_ref: ref,
  state: 'saved',
  title: `实验 ${ref}`,
  version: 1,
  recipe_id: null,
  result_ref: 'result_1',
  trial_count: 0,
  latest_rating: null,
  created_at: '2026-12-11T01:00:00Z',
  updated_at: '2026-12-11T02:00:00Z',
  ...overrides,
})

test('prefill reads only the experiment and option query parameters', () => {
  assert.deepEqual(
    readExperimentPrefill(new URLSearchParams('experiment=result_1&option=option_2')),
    { result_ref: 'result_1', option_id: 'option_2' },
  )
  // 只有 result_ref 时 option 由页面再选，不伪造空串。
  assert.deepEqual(readExperimentPrefill(new URLSearchParams('experiment=%20result_1%20')), {
    result_ref: 'result_1',
  })
  assert.deepEqual(
    readExperimentPrefill(new URLSearchParams('experiment=result_1&option=%20%20')),
    { result_ref: 'result_1' },
  )
  // 没有 result_ref 就不算“从提案带入”。
  assert.equal(readExperimentPrefill(new URLSearchParams('option=option_2')), null)
  assert.equal(readExperimentPrefill(new URLSearchParams('')), null)
})

test('paging stops at the server total and never skips an offset', () => {
  const page = (items, total) => readExperimentPage(envelope({ items, total }))
  const first = page([summary('e1'), summary('e2')], 5)
  const second = page([summary('e3'), summary('e4')], 5)
  const last = page([summary('e5')], 5)
  assert.equal(nextExperimentOffset([first]), 2)
  assert.equal(nextExperimentOffset([first, second]), 4)
  assert.equal(nextExperimentOffset([first, second, last]), undefined)
  // 读满 total 与空页都结束，避免“加载更多”空转。
  assert.equal(nextExperimentOffset([page([summary('e1')], 1)]), undefined)
  assert.equal(nextExperimentOffset([first, page([], 5)]), undefined)
  assert.equal(nextExperimentOffset([]), undefined)
})

test('page merge dedupes refs that shift between pages but keeps the server total', () => {
  const page = (refs, total) =>
    readExperimentPage(envelope({ items: refs.map((ref) => summary(ref)), total }))
  // 翻页期间新实验插到最前，第二页会重复给出 e2。
  const merged = mergeExperimentPages([page(['e1', 'e2'], 3), page(['e2', 'e3'], 3)])
  assert.deepEqual(
    merged.items.map((item) => item.experiment_ref),
    ['e1', 'e2', 'e3'],
  )
  assert.equal(merged.total, 3)
  assert.deepEqual(mergeExperimentPages([]), { items: [], total: 0 })
})

test('list params keep limit 20 and carry the requested offset', () => {
  assert.equal(experimentPageSize, 20)
  assert.deepEqual(experimentListParams({ offset: 20 }), { limit: 20, offset: 20 })
  assert.deepEqual(experimentListParams({ state: 'tried', offset: 40, limit: 20 }), {
    limit: 20,
    offset: 40,
    state: 'tried',
  })
  assert.deepEqual(experimentListParams({ state: 'all', offset: 0 }), {
    limit: 20,
    offset: 0,
  })
})

test('trial and rating refs are required by the experiment detail contract', () => {
  const detail = (overrides) =>
    readExperimentDetail(
      envelope({
        ...summary('e1', { state: 'rated', trial_count: 1 }),
        trials: [
          {
            trial_ref: 'trial_1',
            made_at: '2026-12-11T00:00:00',
            changes: [],
            note: null,
          },
        ],
        ratings: [
          {
            rating_ref: 'rating_1',
            score: 4,
            tasty: true,
            comment: null,
          },
        ],
        payload: {},
        ...overrides,
      }),
    )
  const parsed = detail({})
  assert.equal(parsed.trials[0].trial_ref, 'trial_1')
  assert.equal(parsed.ratings[0].rating_ref, 'rating_1')
  // 缺 ref 说明回包不是这个契约，宁可报错也不生成重复 key。
  assert.throws(() =>
    detail({ trials: [{ made_at: '2026-12-11T00:00:00', changes: [], note: null }] }),
  )
  assert.throws(() => detail({ ratings: [{ score: 4, tasty: true }] }))
})

test('promotion receipt exposes already_promoted instead of swallowing it', () => {
  const receipt = (alreadyPromoted) => ({
    ...summary('e1', { state: 'promoted' }),
    trials: [],
    ratings: [],
    payload: {},
    already_promoted: alreadyPromoted,
  })
  assert.equal(readExperimentPromotion(envelope(receipt(true))).already_promoted, true)
  assert.equal(readExperimentPromotion(envelope(receipt(false))).already_promoted, false)
  // 老回执没有该字段时按 false 处理，不把正常转历史误报成“已转过”。
  assert.equal(
    readExperimentPromotion(envelope({ ...receipt(false), already_promoted: undefined }))
      .already_promoted,
    false,
  )
  assert.throws(() => readExperimentPromotion(envelope({ already_promoted: 'yes' })))
})
