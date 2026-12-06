import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  CORRECTION_REASON,
  lotCorrectionPayload,
  readLotCorrection,
} from '../src/features/fridge/api/inventoryProtocol.ts'
import {
  intakePayload,
  readIntakeSummary,
  readRecipePage,
  readRecordedIntake,
  toIntake,
  toRecipe,
} from '../src/features/recipes/api/recipesProtocol.ts'
import {
  readConversationPage,
  toConversation,
} from '../src/features/chat/api/historyProtocol.ts'
import { readProfile } from '../src/features/profile/api/profileProtocol.ts'
import { newOperationKey } from '../src/shared/api/operationKey.ts'
import {
  PendingContractError,
  requestErrorMessage,
} from '../src/shared/api/apiResponse.ts'

const envelope = (data) => ({ ok: true, request_id: 'req_adapter', data, error: null })
const failure = { ok: false, request_id: 'req_adapter', data: null,
  error: { code: 'VERSION_CONFLICT', message: '内容已变化' } }

const storedFood = {
  id: 'lot_1',
  name: '番茄',
  category: 'fresh',
  quantity: '450',
  unit: 'g',
  storedAt: '2026-10-27T01:00:00Z',
  cookedAt: '2026-10-27T09:15:00Z',
  openedAt: null,
  expiresAt: null,
  longStored: false,
  riskState: 'unknown',
  photo: null,
  illustration: false,
  purchasedAt: '2026-10-26',
  note: '旧备注',
  nutrition: null,
  gaps: [],
  version: 3,
}

const patch = (overrides = {}) => ({
  id: 'lot_1',
  expectedVersion: 3,
  name: '番茄',
  category: 'fresh',
  quantity: '450',
  unit: 'g',
  purchasedAt: '2026-10-26',
  // The dialog shows the Shanghai business date of the stored instant.
  cookedAt: '2026-10-27',
  openedAt: '',
  note: '旧备注',
  energy: '',
  basis: '',
  photos: [],
  baseline: storedFood,
  ...overrides,
})

test('lot corrections submit only changed facts and never downgrade an exact timestamp', () => {
  const untouched = lotCorrectionPayload(patch())
  assert.deepEqual(untouched, { expected_version: 3, reason: CORRECTION_REASON })

  const edited = lotCorrectionPayload(
    patch({
      name: '番茄（已核对）',
      category: 'leftover',
      quantity: '',
      unit: '',
      purchasedAt: '',
      note: '',
      energy: '120',
      basis: '每100g',
      cookedAt: '2026-10-26',
    }),
  )
  assert.equal(edited.name, '番茄（已核对）')
  assert.equal(edited.category, 'leftover')
  // Clearing a stored value is explicit null; omitting would silently keep it.
  assert.equal(edited.quantity, null)
  assert.equal(edited.unit, null)
  assert.equal(edited.purchased_on, null)
  assert.equal(edited.storage_note, '')
  assert.equal(edited.cooked_on, '2026-10-26')
  assert.deepEqual(edited.nutrition, { energy: '120', basis: '每100g' })
  assert.equal('expected_version' in edited, true)
})

test('without the stored batch the adapter never clears a date it has not seen', () => {
  const blind = lotCorrectionPayload({ ...patch(), baseline: undefined, cookedAt: '', purchasedAt: '' })
  assert.equal('cooked_on' in blind, false)
  assert.equal('purchased_on' in blind, false)
  assert.equal(
    lotCorrectionPayload({ ...patch(), baseline: undefined, purchasedAt: '2026-10-20' }).purchased_on,
    '2026-10-20',
  )
})

test('nutrition is only sent as a whole replacement with its own basis', () => {
  assert.equal('nutrition' in lotCorrectionPayload(patch({ energy: '120' })), false)
  assert.equal('nutrition' in lotCorrectionPayload(patch({ basis: '每100g' })), false)
  // A photo-only correction still carries the version and reason but no fields.
  const photosOnly = lotCorrectionPayload(patch({ photos: [{ name: 'a.jpg' }] }))
  assert.equal('nutrition' in photosOnly, false)
  assert.equal(Object.keys(photosOnly).length, 2)
})

test('lot correction responses map back to the display food with the new version', () => {
  const item = {
    lot_id: 'lot_1', name: '番茄', category: 'fresh', quantity: '450.00', unit: 'g',
    stored_at: '2026-10-27T01:00:00Z', cooked_at: '2026-10-27T09:15:00Z', opened_at: null,
    version: 4, information_gaps: [], risk_state: 'expiring',
    expires_at: '2026-10-28T01:00:00Z', purchased_on: '2026-10-26',
    storage_note: '新备注', photo_url: '/api/v1/media/photo_1',
    photo_urls: ['/api/v1/media/photo_1'], nutrition: null,
  }
  const { item: food, inventoryVersion } = readLotCorrection(
    envelope({ item, inventory_version: 9 }),
  )
  assert.equal(food.id, 'lot_1')
  assert.equal(food.quantity, '450.00')
  assert.equal(food.cookedAt, '2026-10-27T09:15:00Z')
  assert.equal(food.purchasedAt, '2026-10-26')
  assert.equal(food.photo, '/api/v1/media/photo_1')
  assert.equal(food.note, '新备注')
  assert.equal(food.riskState, 'expiring')
  assert.equal(inventoryVersion, 9)
  assert.throws(() => readLotCorrection(failure), /API_RESPONSE_FAILED/)
  assert.throws(() => readLotCorrection(envelope({ item, inventory_version: '9' })))
})

test('intake payload keeps the actual portion and never invents nutrient values', () => {
  const body = intakePayload({
    recipeId: 'recipe_1',
    name: '  米饭 ',
    date: '2026-10-28',
    portion: ' 半碗 ',
    energy: '150.5',
    protein: '',
    fat: '',
    carbs: '',
    sodium: '0',
  })
  assert.deepEqual(body, {
    recipe_id: 'recipe_1',
    name: '米饭',
    consumed_on: '2026-10-28',
    portion: '半碗',
    nutrition: {
      basis: 'actual_portion',
      energy: '150.5',
      protein: null,
      fat: null,
      carbs: null,
      sodium: '0',
    },
  })
  assert.equal(intakePayload({ recipeId: null, name: '补录', date: '2026-10-28', portion: '1 份',
    energy: '', protein: '', fat: '', carbs: '', sodium: '' }).nutrition.energy, null)
})

test('recipe history maps frozen DTO fields and rejects unknown statuses', () => {
  const item = {
    id: 'recipe_1', name: '番茄炒蛋', status: 'accepted',
    created_at: '2026-10-27T01:00:00Z', updated_at: '2026-10-27T02:00:00Z',
    mode: '日常新做', duration: '15 分钟', photo_url: null, description: '说明',
    ingredients: ['番茄'], steps: ['炒'], nutrition: null, sources: ['来源'], version: 1,
  }
  const page = readRecipePage(envelope({ recipes_version: 2, items: [item], next_cursor: null }))
  assert.equal(page.recipes_version, 2)
  const recipe = toRecipe(page.items[0])
  assert.equal(recipe.photo, null)
  assert.equal(recipe.nutrition, null)
  assert.equal(recipe.createdAt, '2026-10-27T01:00:00Z')
  assert.throws(
    () => readRecipePage(envelope({ recipes_version: 2, items: [{ ...item, status: 'cooked' }],
      next_cursor: null })),
  )
})

test('recorded intakes and paged intakes share one mapping', () => {
  const item = {
    id: 'intake_1', recipe_id: 'recipe_1', name: '番茄炒蛋', consumed_on: '2026-10-27',
    portion: '半碗', origin: 'recipe',
    nutrition: { energy: '150.5', protein: null, fat: null, carbs: null, sodium: null,
      basis: '本次实际食用：半碗', source: 'user_explicit', basis_kind: 'actual_portion' },
    version: 0,
  }
  const recorded = readRecordedIntake(envelope({ item, recipes_version: 3 }))
  assert.equal(recorded.id, 'intake_1')
  assert.equal(recorded.recipeId, 'recipe_1')
  assert.equal(recorded.name, '番茄炒蛋')
  assert.equal(recorded.portion, '半碗')
  assert.equal(recorded.date, '2026-10-27')
  assert.equal(recorded.origin, 'recipe')
  assert.equal(recorded.nutrition?.basis, '本次实际食用：半碗')
  // Server-owned basis kind stays out of the display model.
  assert.equal('basis_kind' in recorded.nutrition, false)
  assert.deepEqual(toIntake({ ...item, nutrition: { ...item.nutrition } }).recipeId, 'recipe_1')
})

test('history summaries keep the pin version and never merge in health records', () => {
  const summary = {
    id: 'a3f18c02', backend_thread_id: 'conv_1', agent: 'main', title: '标题',
    updated_at: '2026-10-27T01:00:00Z', pinned: true, version: 2, task_id: 'task_1',
  }
  const page = readConversationPage(envelope({ items: [summary], next_cursor: 'next' }))
  const conversation = toConversation(page.items[0])
  assert.equal(conversation.version, 2)
  assert.equal(conversation.backendThreadId, 'conv_1')
  assert.equal(conversation.taskId, 'task_1')
  assert.deepEqual(conversation.messages, [])
  assert.equal(page.next_cursor, 'next')
  assert.throws(() => toConversation({ ...summary, agent: 'health' }), /UNSUPPORTED_CHAT_AGENT/)
  assert.throws(() => readConversationPage(envelope({ items: [{ ...summary, id: 'abc' }],
    next_cursor: null })))
})

test('profile DTO keeps mode, reference and evidence separate', () => {
  const data = {
    profile_version: 4,
    scope: 'household',
    mode: 'personalized',
    label: '已保存的家庭健康资料',
    explicit_preferences: ['少盐'],
    restrictions: ['花生过敏'],
    targets: [{ label: '每日能量', value: '1800', unit: 'kcal', source: 'user_explicit',
      confirmed_at: '2026-11-01T00:00:00Z' }],
    inferred: [{ title: '偏好清淡', description: '近七天多次选择少油做法。', source: 'night',
      evidence_refs: ['e1'], updated_at: '2026-11-02T00:00:00Z',
      state: 'pending_confirmation' }],
    sources: ['user_explicit'],
    default_reference: { config_version: 'v1', applicable_to: '一般成年人', source: 'WHO',
      targets: [], needs: [{ title: '食物多样', description: '搭配均衡', source: 'WHO',
        state: 'reference' }] },
    missing_fields: [],
  }
  const profile = readProfile(envelope(data))
  assert.equal(profile.mode, 'personalized')
  assert.equal(profile.targets[0].value, '1800')
  assert.equal(profile.inferred[0].state, 'pending_confirmation')
  assert.equal(profile.default_reference.needs[0].state, 'reference')
  assert.throws(() => readProfile(envelope({ ...data, mode: 'unknown' })))
  assert.throws(() => readProfile(envelope({ ...data, default_reference: undefined })))
  assert.throws(() => readProfile(failure), /API_RESPONSE_FAILED/)
})

test('intake summary keeps known totals and unknown counts separate', () => {
  const totals = (value, unknown) => ({
    value,
    unit: 'kcal',
    known_records: value === null ? 0 : 2,
    unknown_records: unknown,
  })
  const data = {
    recipes_version: 5,
    scope: 'household',
    timezone: 'Asia/Shanghai',
    start: '2026-12-01',
    end: '2026-12-06',
    record_count: 3,
    outside_count: 1,
    totals: {
      energy: totals('0.3', 1),
      protein: totals(null, 3),
      fat: totals('0', 3),
      carbs: totals(null, 3),
      sodium: totals(null, 3),
    },
    coverage: '仅包含本家庭已确认并记录的实际份量',
  }
  const summary = readIntakeSummary(envelope(data))
  assert.deepEqual(summary, {
    count: 3,
    energy: '0.3',
    protein: null,
    fat: '0',
    carbs: null,
    missingEnergy: 1,
  })
  assert.throws(() => readIntakeSummary(envelope({ ...data, scope: 'personal' })))
  assert.throws(() => readIntakeSummary(envelope({ ...data, totals: { energy: totals('1', 0) } })))
})

test('public error mapping covers the documented codes and transport failures', () => {
  const failure = (code, status = 409) => ({
    isAxiosError: true,
    response: { status, data: { ok: false, request_id: 'req_err', data: null,
      error: { code, message: 'internal wording is never shown' } } },
  })
  assert.equal(
    requestErrorMessage(failure('VERSION_CONFLICT')),
    '内容已发生变化，请刷新后重新审阅。',
  )
  assert.equal(
    requestErrorMessage(failure('IDEMPOTENCY_CONFLICT')),
    '这次操作的内容与先前提交不一致，请核对后重试。',
  )
  assert.equal(
    requestErrorMessage(failure('INVALID_STATE')),
    '当前记录状态不允许这一步操作，请刷新后核对。',
  )
  assert.equal(requestErrorMessage(failure('RATE_LIMITED', 429)), '操作有些频繁，请稍后再试。')
  assert.equal(
    requestErrorMessage(failure('INTERNAL_ERROR', 500)),
    '服务暂时无法处理这一步，请稍后重试。',
  )
  assert.equal(
    requestErrorMessage(failure('CONTRACT_NOT_ENABLED', 503)),
    '这项能力尚未开通，暂时无法使用。',
  )
  assert.equal(
    requestErrorMessage(failure('UNLISTED_BUSINESS_CODE', 409)),
    '操作暂时未能完成，请稍后重试。',
  )
  assert.equal(
    requestErrorMessage({ isAxiosError: true, response: { status: 503 } }),
    '家庭服务暂时不可用，请稍后重试。',
  )
  assert.equal(requestErrorMessage({ isAxiosError: true, response: { status: 401 } }),
    '账号或登录状态无效，请重新登录。')
  assert.equal(requestErrorMessage(new Error('raw internals')), '暂时无法读取内容，请稍后重试。')
  assert.equal(
    requestErrorMessage(new PendingContractError()),
    '相关接口尚未接入，请稍后再试。',
  )
})

test('operation keys satisfy the documented idempotency format', () => {
  const key = newOperationKey()
  assert.match(key, /^[A-Za-z0-9_.:-]{1,128}$/)
  assert.notEqual(key, newOperationKey())
})
