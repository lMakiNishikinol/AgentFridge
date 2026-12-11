import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  foodEventIdError,
  foodEventListParams,
  foodEventPageSize,
  foodListConfirmationPayload,
  foodListSelectionError,
  isFoodEventActionable,
  mergeFoodEventPages,
  nextFoodEventOffset,
  readFoodEvent,
  readFoodEventPage,
  readFoodListAccepted,
  readPendingFoodList,
  resolveInputError,
  resolvePayload,
} from '../src/features/foodEvents/api/foodEventsProtocol.ts'
import { requestErrorMessage } from '../src/shared/api/apiResponse.ts'

const envelope = (data) => ({ ok: true, request_id: 'req_event', data, error: null })

// 对齐 docs/openapi_v0.1.json 的 FoodEvent。
const event = (overrides = {}) => ({
  event_id: 'event_1',
  event_version: 3,
  state: 'waiting_user',
  direction: 'in',
  questions: [{ field: 'name', question: '这是什么？', choices: ['牛奶', '酸奶'] }],
  items: [{ name: '牛奶', quantity: '1', unit: '盒', lot_id: null }],
  inference_run_id: 'run_1',
  resolution_source: null,
  images: [
    {
      frame_id: 'frame_1',
      media_ref: 'media_1',
      sha256: 'a'.repeat(64),
    },
  ],
  ...overrides,
})

const binding = {
  event_id: 'event_1',
  observed_event_version: 3,
  inference_run_id: 'run_1',
  observation_ref: 'observation_1',
  observation_version: 1,
  observation_sha256: 'b'.repeat(64),
}

test('food event parsing keeps the openapi fields and tolerates missing images', () => {
  const parsed = readFoodEvent(envelope(event()))
  assert.equal(parsed.event_id, 'event_1')
  assert.equal(parsed.event_version, 3)
  assert.equal(parsed.images.length, 1)
  assert.equal(parsed.images[0].media_ref, 'media_1')
  // images 不在 openapi required 中：历史事件没有裁图时补成空数组。
  const withoutImages = { ...event(), images: undefined }
  assert.deepEqual(readFoodEvent(envelope(withoutImages)).images, [])
  // 状态枚举只认 openapi 的五个取值。
  assert.throws(() => readFoodEvent(envelope(event({ state: 'done' }))))
  assert.throws(() => readFoodEvent(envelope(event({ event_id: 'has space' }))))
})

test('pending food list and accepted receipt follow the same envelope contract', () => {
  const pending = readPendingFoodList(
    envelope({
      binding,
      items: [
        { food_index: 0, name: '牛奶', alternatives: ['鲜牛奶'] },
        { food_index: 1, name: null, alternatives: [] },
      ],
    }),
  )
  assert.equal(pending.items.length, 2)
  assert.equal(pending.items[1].name, null)
  assert.equal(pending.binding.observation_sha256, 'b'.repeat(64))
  assert.throws(() =>
    readPendingFoodList(envelope({ binding: { ...binding, observation_sha256: 'x' }, items: [] })),
  )
  assert.equal(readFoodListAccepted(envelope({ task_id: 'task_1' })).task_id, 'task_1')
  assert.throws(() => readFoodListAccepted(envelope({})))
})

test('food list confirmation needs two known indices and passes binding through', () => {
  const pending = readPendingFoodList(
    envelope({
      binding,
      items: [
        { food_index: 0, name: '牛奶', alternatives: [] },
        { food_index: 1, name: '酸奶', alternatives: [] },
        { food_index: 2, name: '黄油', alternatives: [] },
      ],
    }),
  )
  assert.match(foodListSelectionError(pending, []), /至少选择两项/)
  assert.match(foodListSelectionError(pending, [0]), /至少选择两项/)
  assert.match(foodListSelectionError(pending, [0, 0]), /至少选择两项/)
  assert.match(foodListSelectionError(pending, [0, 9]), /不在这次待确认清单里/)
  assert.equal(foodListSelectionError(pending, [2, 0]), null)
  const payload = foodListConfirmationPayload(pending, [2, 0, 2])
  // binding 原样回传，索引去重升序；顺序不影响后端判定。
  assert.deepEqual(payload.binding, pending.binding)
  assert.deepEqual(payload.food_indices, [0, 2])
})

test('resolve payload requires one item with quantity and trims optional fields', () => {
  const base = {
    expected_event_version: 3,
    direction: 'in',
    items: [{ name: ' 牛奶 ', quantity: ' 1 ', unit: ' 盒 ', lot_id: '' }],
  }
  assert.equal(resolveInputError(base), null)
  assert.deepEqual(resolvePayload(base), {
    expected_event_version: 3,
    direction: 'in',
    items: [{ name: '牛奶', quantity: '1', unit: '盒', lot_id: null }],
  })
  assert.match(
    resolveInputError({ ...base, items: [{ name: '', quantity: '1' }] }),
    /请填写食品名称/,
  )
  assert.match(
    resolveInputError({ ...base, items: [{ name: '牛奶', quantity: '' }] }),
    /请填写数量/,
  )
  assert.match(
    resolveInputError({ ...base, items: [{ name: '牛奶', quantity: '1.23456' }] }),
    /数量格式/,
  )
  // 取出必须带原批次，否则后端会 422。
  assert.match(
    resolveInputError({
      expected_event_version: 3,
      direction: 'out',
      items: [{ name: '牛奶', quantity: '1', lot_id: '' }],
    }),
    /lot_id/,
  )
  assert.equal(
    resolveInputError({
      expected_event_version: 3,
      direction: 'out',
      items: [{ name: '牛奶', quantity: '1', lot_id: 'lot_1' }],
    }),
    null,
  )
})

test('event ids are validated before any request is sent', () => {
  assert.match(foodEventIdError(''), /请填写事件编号/)
  assert.match(foodEventIdError('a b'), /只能包含/)
  assert.equal(foodEventIdError(' event_1 '), null)
  assert.equal(foodEventIdError('event-1.a:b_c'), null)
})

test('event list pages keep the server total, state param and offset progress', () => {
  const summary = (ref, overrides = {}) => ({
    event_id: ref,
    event_version: 1,
    state: 'waiting_user',
    direction: 'in',
    item_count: 1,
    received_at: '2026-12-11T02:00:00Z',
    images: [],
    ...overrides,
  })
  const page = (items, total) => readFoodEventPage(envelope({ items, total }))
  const first = page([summary('e1'), summary('e2')], 5)
  assert.equal(first.total, 5)
  assert.equal(first.items[0].item_count, 1)
  assert.deepEqual(first.items[0].images, [])
  // 状态过滤与分页都是服务端参数：state 为空时不发该参数。
  assert.deepEqual(foodEventListParams({}), { limit: 20, offset: 0 })
  assert.deepEqual(foodEventListParams({ state: 'all', offset: 40 }), {
    limit: 20,
    offset: 40,
  })
  assert.deepEqual(foodEventListParams({ state: 'waiting_user', limit: 20 }), {
    limit: 20,
    offset: 0,
    state: 'waiting_user',
  })
  assert.equal(foodEventPageSize, 20)
  const second = page([summary('e3'), summary('e4')], 5)
  const last = page([summary('e5')], 5)
  assert.equal(nextFoodEventOffset([first]), 2)
  assert.equal(nextFoodEventOffset([first, second]), 4)
  assert.equal(nextFoodEventOffset([first, second, last]), undefined)
  assert.equal(nextFoodEventOffset([first, page([], 5)]), undefined)
  assert.equal(nextFoodEventOffset([]), undefined)
  // 契约字段缺失或越界一律拒绝，不静默补默认值。
  assert.throws(() => page([summary('e1', { item_count: 101 })], 1))
  assert.throws(() => page([{ event_id: 'e1', state: 'waiting_user' }], 1))
})

test('event list pages dedupe refs that shift between pages', () => {
  const summary = (ref) => ({
    event_id: ref,
    event_version: 1,
    state: 'queued',
    direction: 'ambiguous',
    item_count: 0,
    received_at: '2026-12-11T02:00:00Z',
    images: [],
  })
  const page = (refs, total) =>
    readFoodEventPage(envelope({ items: refs.map(summary), total }))
  const merged = mergeFoodEventPages([page(['e1', 'e2'], 3), page(['e2', 'e3'], 3)])
  assert.deepEqual(
    merged.items.map((item) => item.event_id),
    ['e1', 'e2', 'e3'],
  )
  assert.equal(merged.total, 3)
  assert.deepEqual(mergeFoodEventPages([]), { items: [], total: 0 })
})

test('resolved and rejected events stop offering actions', () => {
  assert.equal(isFoodEventActionable(readFoodEvent(envelope(event()))), true)
  assert.equal(
    isFoodEventActionable(readFoodEvent(envelope(event({ state: 'resolved' })))),
    false,
  )
  assert.equal(
    isFoodEventActionable(readFoodEvent(envelope(event({ state: 'rejected' })))),
    false,
  )
})

test('food event 409 codes are explained in Chinese', () => {
  const conflict = (code) => ({
    isAxiosError: true,
    response: {
      status: 409,
      data: { ok: false, request_id: 'req_event', data: null, error: { code, message: 'raw' } },
    },
  })
  assert.equal(
    requestErrorMessage(conflict('VERSION_CONFLICT')),
    '内容已发生变化，请刷新后重新审阅。',
  )
  assert.equal(
    requestErrorMessage(conflict('INVALID_STATE')),
    '当前记录状态不允许这一步操作，请刷新后核对。',
  )
})
