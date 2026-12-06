import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'
import { decimalSchema, nutritionSchema } from '../../../shared/nutrition/nutrition.ts'
import { businessDate } from '../../../shared/utils/businessTime.ts'
import type { Food, FoodPatch, InventoryPage } from '../types/fridge.ts'

// Backend lot corrections need an audited reason; the card dialog collects facts,
// not free-form motives, so the adapter states the action it actually performed.
export const CORRECTION_REASON = '用户在冰箱卡片补充或修正批次资料'

const inventoryItemSchema = z.object({
  lot_id: z.string(),
  name: z.string(),
  category: z.enum(['fresh', 'leftover', 'snack', 'unknown']),
  quantity: decimalSchema.nullable(),
  unit: z.string().nullable(),
  stored_at: z.iso.datetime({ offset: true }).nullable(),
  cooked_at: z.iso.datetime({ offset: true }).nullable(),
  opened_at: z.iso.datetime({ offset: true }).nullable(),
  version: z.number().int().nonnegative(),
  information_gaps: z.array(z.string()),
  risk_state: z.string(),
  expires_at: z.iso.datetime({ offset: true }).nullable().optional(),
  expiry_source: z.string().nullable().optional(),
  expiry_state: z.enum(['unknown', 'not_due', 'expiring', 'expired']).optional(),
  long_stored: z.boolean().optional(),
  long_storage_state: z.string().optional(),
  long_storage_days: z.number().int().nullable().optional(),
  purchased_on: z.iso.date().nullable().optional(),
  cooked_on: z.iso.date().nullable().optional(),
  opened_on: z.iso.date().nullable().optional(),
  storage_note: z.string().optional(),
  nutrition: nutritionSchema.nullable().optional(),
  photo_url: z.string().nullable().optional(),
  photo_urls: z.array(z.string()).optional(),
  photo_state: z.enum(['none', 'evidence_only']).optional(),
})

const inventorySchema = z.object({
  inventory_version: z.number().int().nonnegative(),
  next_cursor: z.string().nullable(),
  items: z.array(inventoryItemSchema),
})

const correctionSchema = z.object({
  item: inventoryItemSchema,
  inventory_version: z.number().int().nonnegative(),
})

export type InventoryItem = z.infer<typeof inventoryItemSchema>

export function toFood(item: InventoryItem): Food {
  return {
    id: item.lot_id,
    name: item.name,
    category: item.category,
    quantity: item.quantity,
    unit: item.unit,
    storedAt: item.stored_at,
    // An explicit instant wins over the date-only user fact; neither invents a time.
    cookedAt: item.cooked_at ?? item.cooked_on ?? null,
    openedAt: item.opened_at ?? item.opened_on ?? null,
    version: item.version,
    gaps: item.information_gaps,
    // Preserve explicit W07 facts; a risk hint never invents an expiry timestamp.
    riskState: item.risk_state,
    expiresAt: item.expires_at ?? null,
    longStored: item.long_stored ?? false,
    photo: item.photo_url ?? item.photo_urls?.[0] ?? null,
    illustration: false,
    nutrition: item.nutrition ?? null,
    purchasedAt: item.purchased_on ?? null,
    note: item.storage_note ?? '',
  }
}

export function readInventory(body: unknown): InventoryPage {
  const data = readApiData(body, inventorySchema)
  return {
    version: data.inventory_version,
    nextCursor: data.next_cursor,
    items: data.items.map(toFood),
  }
}

export function readLotCorrection(body: unknown): { item: Food; inventoryVersion: number } {
  const data = readApiData(body, correctionSchema)
  return { item: toFood(data.item), inventoryVersion: data.inventory_version }
}

function baselineDate(value: string | null): string {
  return value ? businessDate(value) : ''
}

// Only changed facts are submitted: omitted fields keep their stored precision,
// null clears a value, and an unchanged date never downgrades an exact instant.
function dateChange(input: string, stored: string | null, known: boolean): string | null | undefined {
  const value = input.trim()
  // Without the stored batch an unchanged date cannot be proven, so the adapter
  // never clears a date it has not seen.
  if (!known) return value ? value : undefined
  if (value === baselineDate(stored)) return undefined
  return value ? value : null
}

export function lotCorrectionPayload(input: FoodPatch): Record<string, unknown> {
  const baseline = input.baseline
  const payload: Record<string, unknown> = {
    expected_version: input.expectedVersion,
    reason: CORRECTION_REASON,
  }
  const name = input.name.trim()
  if (name && name !== baseline?.name) payload.name = name
  if (input.category !== baseline?.category) payload.category = input.category
  const quantity = input.quantity.trim()
  if (quantity) {
    if (quantity !== baseline?.quantity) payload.quantity = quantity
  } else if (baseline?.quantity != null) {
    payload.quantity = null
  }
  const unit = input.unit.trim()
  if (unit) {
    if (unit !== baseline?.unit) payload.unit = unit
  } else if (baseline?.unit != null) {
    payload.unit = null
  }
  const purchasedOn = dateChange(input.purchasedAt, baseline?.purchasedAt ?? null, Boolean(baseline))
  if (purchasedOn !== undefined) payload.purchased_on = purchasedOn
  const cookedOn = dateChange(input.cookedAt, baseline?.cookedAt ?? null, Boolean(baseline))
  if (cookedOn !== undefined) payload.cooked_on = cookedOn
  const openedOn = dateChange(input.openedAt, baseline?.openedAt ?? null, Boolean(baseline))
  if (openedOn !== undefined) payload.opened_on = openedOn
  const note = input.note.trim()
  if (note !== (baseline?.note ?? '')) payload.storage_note = note
  const energy = input.energy.trim()
  const basis = input.basis.trim()
  // Nutrition is a whole-object replacement on the server, so it is only sent
  // when the user actually supplies a new figure with its own basis.
  if (energy && basis) payload.nutrition = { energy, basis }
  return payload
}

export function lotCorrectionForm(payload: Record<string, unknown>, photos: File[]): FormData {
  const form = new FormData()
  form.append('metadata', JSON.stringify(payload))
  for (const photo of photos) form.append('files', photo, photo.name)
  return form
}
