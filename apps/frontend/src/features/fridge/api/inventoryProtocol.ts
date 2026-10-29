import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'
import { decimalSchema } from '../../../shared/nutrition/nutrition.ts'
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
      cookedAt: item.cooked_at,
      openedAt: item.opened_at,
      version: item.version,
      gaps: item.information_gaps,
      // Extension fields require an agreed W07 mapping; risk_state never implies an expiry timestamp.
      expiresAt: null,
      longStored: false,
      photo: null,
      illustration: false,
      nutrition: null,
      purchasedAt: null,
      note: '',
    })),
  }
}
