import assert from 'node:assert/strict'
import { test } from 'node:test'
import { QueryClient } from '@tanstack/react-query'
import { readInventory } from '../src/features/fridge/api/inventoryProtocol.ts'
import { foodStatus } from '../src/features/fridge/utils/foodStatus.ts'
import { parseUpdatesEvent, updatesEventNames } from '../src/shared/api/updatesEvents.ts'
import { invalidateUpdates } from '../src/shared/query/invalidateUpdates.ts'
import { queryKeys } from '../src/shared/query/queryKeys.ts'

test('inventory preserves explicit backend dates, evidence, nutrition and storage notes', () => {
  const nutrition = { energy: '0', protein: null, fat: null, carbs: null, sodium: null,
    basis: '每份', basis_kind: 'per_serving', source: 'user_explicit' }
  const data = readInventory({ ok: true, request_id: 'review', error: null, data: {
    inventory_version: 2, next_cursor: null, items: [{
      lot_id: 'lot_1', name: '开放名称', category: 'snack', quantity: null, unit: null,
      stored_at: null, cooked_at: '2026-10-27T09:15:00Z', opened_at: null,
      version: 1, information_gaps: [], risk_state: 'cold_chain_warning',
      expires_at: '2026-10-30T00:00:00Z', long_stored: true,
      purchased_on: '2026-10-26', cooked_on: '2026-10-27', opened_on: '2026-10-28',
      photo_url: '/api/v1/media/photo_evidence', storage_note: '用户明确提供的备注', nutrition,
    }],
  } })
  const food = data.items[0]
  assert.equal(food.expiresAt, '2026-10-30T00:00:00Z')
  assert.equal(food.longStored, true)
  assert.equal(food.photo, '/api/v1/media/photo_evidence')
  assert.equal(food.illustration, false)
  assert.equal(food.nutrition.energy, '0')
  assert.equal(food.nutrition.protein, null)
  assert.equal(food.purchasedAt, '2026-10-26')
  assert.equal(food.cookedAt, '2026-10-27T09:15:00Z')
  assert.equal(food.openedAt, '2026-10-28')
  assert.equal(food.note, '用户明确提供的备注')
  assert.equal(food.riskState, 'cold_chain_warning')
  assert.equal(foodStatus(food).kind, 'risk')
  assert.equal(foodStatus(food).danger, true)
})

test('recipes updates refresh only the current identity recipe and intake views', async () => {
  assert.ok(updatesEventNames.includes('recipes.updated'))
  const event = parseUpdatesEvent('recipes.updated', '{"recipes_version":2}')
  assert.equal(event.type, 'recipes.updated')
  const client = new QueryClient()
  const recipes = queryKeys.recipes('home-a')
  const other = queryKeys.recipes('home-b')
  const inventory = queryKeys.inventory('home-a')
  for (const key of [recipes, other, inventory]) client.setQueryData(key, { version: 1 })
  try {
    await invalidateUpdates(client, 'home-a', event)
    assert.equal(client.getQueryState(recipes).isInvalidated, true)
    assert.equal(client.getQueryState(other).isInvalidated, false)
    assert.equal(client.getQueryState(inventory).isInvalidated, false)
  } finally { client.clear() }
})
