import assert from 'node:assert/strict'
import { test } from 'node:test'
import { foodStatus, mergeInventoryPages } from '../src/features/fridge/utils/foodStatus.ts'
import { readInventory } from '../src/features/fridge/api/inventoryProtocol.ts'
import { foodEditSchema, photoValidation } from '../src/features/fridge/forms/foodEditSchema.ts'
import { intakeFormSchema } from '../src/features/recipes/forms/intakeFormSchema.ts'
import { intakeSummary } from '../src/features/recipes/utils/intakeSummary.ts'
import { previewRecipesGateway } from '../src/features/recipes/preview/previewRecipes.ts'
import { previewFridgeGateway } from '../src/features/fridge/preview/previewFridge.ts'
import { sumKnownDecimals } from '../src/shared/nutrition/nutrition.ts'
import { businessDate, dateRange } from '../src/shared/utils/businessTime.ts'
import { clearPreviewWorkspace } from '../src/shared/utils/previewStorage.ts'
import { adaptHealthProfile } from '../src/features/profile/utils/healthView.ts'
import { makePreviewProfile } from '../src/features/profile/preview/previewProfile.ts'

test('expiry distinguishes the exact 24h and zero boundaries, old storage, and unknown dates', () => {
  const now = Date.parse('2026-10-28T12:00:00+08:00')
  const item = (hours) => ({
    expiresAt: new Date(now + hours * 3_600_000).toISOString(),
    longStored: false,
  })
  assert.equal(foodStatus(item(24), now).kind, 'soon')
  assert.equal(foodStatus(item(24.001), now).danger, false)
  assert.equal(foodStatus(item(0), now).kind, 'expired')
  assert.equal(foodStatus(item(-1), now).kind, 'expired')
  assert.equal(foodStatus({ expiresAt: null, longStored: true }, now).kind, 'long')
  assert.equal(foodStatus({ expiresAt: null, longStored: true }, now).danger, false)
  assert.equal(foodStatus({ expiresAt: 'invalid', longStored: false }, now).kind, 'unknown')
})

test('inventory rejects malformed DTOs and never invents expiry, images, or nutrition', () => {
  const item = {
    lot_id: 'one',
    name: '同名食材',
    category: 'fresh',
    quantity: '0.00',
    unit: 'g',
    stored_at: null,
    cooked_at: null,
    opened_at: null,
    version: 1,
    information_gaps: [],
    risk_state: 'unknown',
  }
  const envelope = (items) => ({
    ok: true,
    request_id: 'read-test',
    error: null,
    data: { inventory_version: 2, next_cursor: null, items },
  })
  const response = readInventory(envelope([item, { ...item, lot_id: 'two' }]))
  assert.equal(response.items.length, 2)
  assert.equal(response.items[0].quantity, '0.00')
  assert.equal(response.items[0].expiresAt, null)
  assert.equal(response.items[0].nutrition, null)
  assert.equal(response.items[0].photo, null)
  assert.throws(() => readInventory(envelope([{ ...item, category: 'FRESH' }])))
  assert.throws(() => readInventory(envelope([{ ...item, quantity: 2 }])))
})

test('cursor pages never combine different inventory versions or merge lots by food name', () => {
  const first = { version: 1, items: [{ id: 'one', name: 'same' }], nextCursor: 'next' }
  const second = {
    version: 1,
    items: [
      { id: 'two', name: 'same' },
      { id: 'one', name: 'same' },
    ],
    nextCursor: null,
  }
  assert.equal(mergeInventoryPages([first, second]).items.length, 2)
  assert.deepEqual(mergeInventoryPages([first, { ...second, version: 2 }]), {
    consistent: false,
    items: [],
  })
})

test('nutrition preserves unknown and actual zero with exact decimal totals', () => {
  assert.equal(sumKnownDecimals([null, null]), null)
  assert.equal(sumKnownDecimals(['0.00', null]), '0')
  assert.equal(sumKnownDecimals(['0.1', '0.2', null]), '0.3')
  assert.equal(sumKnownDecimals(['9007199254740993.12', '0.88']), '9007199254740994')
  const item = {
    date: '2026-10-28',
    nutrition: { energy: null, protein: '0', carbs: null, fat: null },
  }
  const summary = intakeSummary([item, { ...item, date: '2026-10-27' }], {
    start: '2026-10-28',
    end: '2026-10-28',
  })
  assert.equal(summary.count, 1)
  assert.equal(summary.energy, null)
  assert.equal(summary.protein, '0')
  assert.equal(summary.missingEnergy, 1)
})

test('food forms require evidence and units, validate dates and reject inappropriate photos', () => {
  const base = {
    name: '',
    category: 'unknown',
    quantity: '',
    unit: '',
    purchasedAt: '',
    cookedAt: '',
    openedAt: '',
    note: '',
    energy: '',
    basis: '',
    photoCount: 0,
  }
  assert.equal(foodEditSchema.safeParse(base).success, false)
  assert.equal(foodEditSchema.safeParse({ ...base, photoCount: 1 }).success, true)
  assert.equal(foodEditSchema.safeParse({ ...base, name: '苹果', energy: '20' }).success, false)
  assert.equal(foodEditSchema.safeParse({ ...base, name: '苹果', quantity: '1' }).success, false)
  assert.equal(
    foodEditSchema.safeParse({ ...base, name: '苹果', quantity: '0', unit: 'g' }).success,
    false,
  )
  assert.equal(
    foodEditSchema.safeParse({ ...base, name: '苹果', purchasedAt: '2026-02-30' }).success,
    false,
  )
  assert.equal(
    foodEditSchema.safeParse({ ...base, name: '苹果', purchasedAt: '2999-01-01' }).success,
    false,
  )
  assert.equal(photoValidation([{ size: 5 * 1024 * 1024, type: 'image/jpeg' }]), null)
  assert.match(photoValidation([{ size: 5 * 1024 * 1024 + 1, type: 'image/jpeg' }]), /5MB/)
  assert.match(photoValidation([{ size: 10, type: 'image/svg+xml' }]), /JPEG/)
  assert.match(
    photoValidation(Array.from({ length: 4 }, () => ({ size: 10, type: 'image/png' }))),
    /3/,
  )
  // Web contract: 14 integer digits and 4 decimals for lots.
  assert.equal(
    foodEditSchema.safeParse({ ...base, name: '苹果', quantity: '1234567890.1234', unit: 'g' })
      .success,
    true,
  )
  assert.equal(
    foodEditSchema.safeParse({ ...base, name: '苹果', quantity: '1.12345', unit: 'g' }).success,
    false,
  )
  assert.equal(
    foodEditSchema.safeParse({ ...base, name: '苹果', quantity: '123456789012345', unit: 'g' })
      .success,
    false,
  )
})

test('recording intake requires an actual portion but never fills missing nutrient numbers', () => {
  const values = {
    name: '食物',
    date: businessDate(),
    portion: '',
    energy: '',
    protein: '',
    carbs: '',
    fat: '',
    sodium: '',
  }
  assert.equal(intakeFormSchema.safeParse(values).success, false)
  assert.equal(intakeFormSchema.parse({ ...values, portion: '半份' }).energy, '')
  assert.equal(
    intakeFormSchema.safeParse({ ...values, portion: '半份', date: '2999-01-01' }).success,
    false,
  )
  assert.equal(
    intakeFormSchema.safeParse({ ...values, portion: '半份', energy: '-1' }).success,
    false,
  )
  // Web contract: 10 integer digits and 4 decimals for actual-portion nutrients.
  assert.equal(
    intakeFormSchema.safeParse({ ...values, portion: '半份', energy: '1234567890.1234' }).success,
    true,
  )
  assert.equal(
    intakeFormSchema.safeParse({ ...values, portion: '半份', energy: '12345678901' }).success,
    false,
  )
  assert.equal(
    intakeFormSchema.safeParse({ ...values, portion: '半份', energy: '1.12345' }).success,
    false,
  )
})

test('business date and seven-day boundaries follow Shanghai rather than host timezone', () => {
  const now = new Date('2026-10-27T17:00:00Z')
  assert.equal(businessDate(now), '2026-10-28')
  assert.deepEqual(dateRange(7, now), { start: '2026-10-22', end: '2026-10-28' })
})

test('preview writes are isolated, do not count accepted recipes, preserve facts, and reset at logout', async () => {
  const storage = new Map([['agentfridge.theme', 'dark']])
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable: true,
    value: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
      key: (index) => [...storage.keys()][index] ?? null,
      get length() {
        return storage.size
      },
    },
  })
  clearPreviewWorkspace()
  const workspace = await previewRecipesGateway.read()
  const accepted = workspace.recipes.find((recipe) => recipe.status === 'accepted')
  assert.equal(
    workspace.intakes.some((intake) => intake.recipeId === accepted.id),
    false,
  )
  const previousCount = workspace.intakes.length
  await previewRecipesGateway.recordIntake({
    recipeId: accepted.id,
    name: accepted.name,
    date: businessDate(),
    portion: '半份',
    energy: '',
    protein: '',
    carbs: '',
    fat: '',
    sodium: '',
  })
  assert.equal((await previewRecipesGateway.read()).intakes.length, previousCount + 1)
  const food = (await previewFridgeGateway.list(null)).items.find(
    (entry) => entry.category === 'leftover',
  )
  const changed = await previewFridgeGateway.update({
    id: food.id,
    expectedVersion: food.version,
    name: '演示修改',
    category: food.category,
    quantity: '1',
    unit: '份',
    purchasedAt: businessDate(),
    cookedAt: businessDate(food.cookedAt),
    openedAt: '',
    note: '手动说明',
    energy: '',
    basis: '',
    photos: [],
  })
  assert.equal(changed.cookedAt, food.cookedAt)
  assert.equal(changed.note, '手动说明')
  await assert.rejects(
    previewFridgeGateway.update({ ...changed, id: food.id, expectedVersion: food.version }),
  )
  clearPreviewWorkspace()
  assert.equal((await previewRecipesGateway.read()).intakes.length, previousCount)
  assert.notEqual(
    (await previewFridgeGateway.list(null)).items.find((entry) => entry.id === food.id).name,
    '演示修改',
  )
  assert.equal(storage.get('agentfridge.theme'), 'dark')
  assert.equal(
    [...storage.keys()].some((key) => key.startsWith('agentfridge.preview.')),
    false,
  )
})

test('preview inventory filters mirror the server contract', async () => {
  const storage = new Map()
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable: true,
    value: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
  })
  clearPreviewWorkspace()
  const all = await previewFridgeGateway.list(null)
  const fresh = await previewFridgeGateway.list(null, undefined, { category: 'fresh' })
  assert.ok(fresh.items.length > 0 && fresh.items.length < all.items.length)
  assert.equal(
    fresh.items.every((item) => item.category === 'fresh'),
    true,
  )
  const named = await previewFridgeGateway.list(null, undefined, { q: '番茄' })
  assert.deepEqual(
    named.items.map((item) => item.name),
    ['番茄'],
  )
  assert.equal((await previewFridgeGateway.list(null, undefined, { q: '不存在的食物' })).items.length, 0)
})

test('real empty health data is not a default profile; synthetic references and inference stay separate', () => {
  const reference = {
    config_version: 'test-reference',
    applicable_to: '尚未建立个性化资料的家庭',
    source: '世界卫生组织《健康膳食》',
    targets: [],
    needs: [
      {
        title: '食物多样，搭配均衡',
        description: '结合可用食材搭配蔬菜水果与全谷物。',
        source: '世界卫生组织《健康膳食》',
        state: 'reference',
      },
    ],
  }
  const empty = adaptHealthProfile({
    profile_version: 0,
    scope: 'household',
    mode: 'default',
    label: '默认，未个性化',
    explicit_preferences: [],
    restrictions: [],
    targets: [],
    inferred: [],
    sources: [],
    default_reference: reference,
    missing_fields: ['personalized_profile'],
  })
  assert.equal(empty.mode, 'default')
  assert.equal(empty.targets.every((target) => target.value === null), true)
  assert.equal(empty.needs.some((need) => need.state === 'reference'), true)
  assert.equal(empty.needs.some((need) => need.description === '尚未建立个性化资料'), true)
  assert.equal(empty.sources.some((source) => source.includes('test-reference')), true)

  const personalized = adaptHealthProfile({
    profile_version: 4,
    scope: 'household',
    mode: 'personalized',
    label: '已保存的家庭健康资料',
    explicit_preferences: ['少盐'],
    restrictions: ['花生过敏'],
    targets: [
      {
        label: '每日能量',
        value: '1800',
        unit: 'kcal',
        source: 'user_explicit',
        confirmed_at: '2026-11-01T00:00:00Z',
      },
    ],
    inferred: [
      {
        title: '偏好清淡',
        description: '近七天多次选择少油做法。',
        source: 'night',
        evidence_refs: ['evidence-1', 'evidence-2'],
        updated_at: '2026-11-02T00:00:00Z',
        state: 'pending_confirmation',
      },
    ],
    sources: ['user_explicit'],
    default_reference: reference,
    missing_fields: [],
  })
  assert.equal(personalized.targets[0].value, '1800')
  assert.match(personalized.targets[0].note, /已确认/)
  assert.equal(personalized.needs.some((need) => need.state === 'pending'), true)
  const previewDefault = makePreviewProfile('default')
  assert.equal(previewDefault.mode, 'default')
  assert.equal(previewDefault.targets.every((target) => target.value === null), true)
  const previewPersonalized = makePreviewProfile('personalized')
  assert.equal(previewPersonalized.mode, 'personalized')
  assert.equal(previewPersonalized.needs.some((need) => need.state === 'pending'), true)
})
