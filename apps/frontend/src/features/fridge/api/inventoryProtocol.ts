import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'
import { decimalSchema, nutritionSchema } from '../../../shared/nutrition/nutrition.ts'
import type { InventoryPage } from '../types/fridge.ts'

const inventorySchema = z.object({
  inventory_version: z.number().int().nonnegative(),
  next_cursor: z.string().nullable(),
  items: z.array(
    z.object({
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
      long_stored: z.boolean().optional(),
      purchased_on: z.iso.date().nullable().optional(),
      cooked_on: z.iso.date().nullable().optional(),
      opened_on: z.iso.date().nullable().optional(),
      photo_url: z.string().nullable().optional(),
      photo_urls: z.array(z.string()).optional(),
      storage_note: z.string().optional(),
      nutrition: nutritionSchema.nullable().optional(),
    }),
  ),
})

export function readInventory(body: unknown): InventoryPage {
  const data = readApiData(body, inventorySchema)
  return {
    version: data.inventory_version,
    nextCursor: data.next_cursor,
    items: data.items.map((item) => ({
      id: item.lot_id,
      name: item.name,
      category: item.category,
      quantity: item.quantity,
      unit: item.unit,
      storedAt: item.stored_at,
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
    })),
  }
}
