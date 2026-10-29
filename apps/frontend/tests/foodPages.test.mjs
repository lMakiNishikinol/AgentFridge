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

test('real empty health data is not a default profile; synthetic references and inference stay separate', () => {
  const view = adaptHealthProfile({
    targets: {},
    explicit_preferences: [],
    restrictions: [],
    inferred: [],
    sources: [],
    profile_version: 0,
  })
  assert.equal(view.mode, 'unknown')
  assert.equal(
    view.targets.every((target) => target.value === null),
    true,
  )
  const reference = makePreviewProfile('default')
  assert.equal(reference.mode, 'default')
  assert.equal(
    reference.targets.every((target) => target.value === null),
    true,
  )
  const personalized = makePreviewProfile('personalized')
  assert.equal(personalized.mode, 'personalized')
  assert.equal(
    personalized.needs.some((need) => need.state === 'pending'),
    true,
  )
})
