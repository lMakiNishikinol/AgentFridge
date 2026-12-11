import { z } from 'zod'
import {
  decimalSchema,
  nutritionSchema,
} from '../../../shared/nutrition/nutrition.ts'

export const foodCategories = ['fresh', 'leftover', 'snack', 'unknown'] as const
export const categoryLabels = {
  fresh: '新鲜食材',
  leftover: '剩菜',
  snack: '零食',
  unknown: '未知食材',
} as const
export const foodSchema = z.object({
  id: z.string(),
  name: z.string(),
  category: z.enum(foodCategories),
  quantity: decimalSchema.nullable(),
  unit: z.string().nullable(),
  storedAt: z.string().nullable(),
  cookedAt: z.string().nullable(),
  openedAt: z.string().nullable(),
  expiresAt: z.string().nullable(),
  longStored: z.boolean(),
  riskState: z.string().optional(),
  photo: z.string().nullable(),
  illustration: z.boolean(),
  purchasedAt: z.string().nullable(),
  note: z.string(),
  nutrition: nutritionSchema.nullable(),
  gaps: z.array(z.string()),
  version: z.number().int(),
})
export type Food = z.infer<typeof foodSchema>
export interface InventoryPage {
  version: number
  items: Food[]
  nextCursor: string | null
}

export interface FoodPatch {
  id: string
  expectedVersion: number
  name: string
  category: Food['category']
  quantity: string
  unit: string
  purchasedAt: string
  cookedAt: string
  openedAt: string
  note: string
  energy: string
  basis: string
  photos: File[]
  /** Stored batch the dialog was opened on; adapters diff it to omit unchanged facts. */
  baseline?: Food
}

export interface InventoryFilters {
  category?: Food['category']
  q?: string
}

export interface FoodRemoval {
  id: string
  expectedVersion: number
  reason: string
}
export interface FridgeGateway {
  remove(input: FoodRemoval): Promise<void>
  list(
    cursor: string | null,
    signal?: AbortSignal,
    filters?: InventoryFilters,
  ): Promise<InventoryPage>
  update(input: FoodPatch): Promise<Food>
}
