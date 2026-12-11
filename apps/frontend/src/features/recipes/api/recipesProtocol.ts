import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'
import {
  decimalSchema,
  nutritionSchema,
} from '../../../shared/nutrition/nutrition.ts'
import type {
  Intake,
  IntakeSummaryView,
  Recipe,
  RecipeFilters,
  RecordIntakeInput,
} from '../types/recipes.ts'

const recipeItemSchema = z.object({
  id: z.string(),
  name: z.string(),
  status: z.enum(['accepted', 'prepared', 'eaten']),
  created_at: z.iso.datetime({ offset: true }),
  updated_at: z.iso.datetime({ offset: true }),
  mode: z.string(),
  duration: z.string(),
  photo_url: z.string().nullable().optional(),
  description: z.string(),
  ingredients: z.array(z.string()),
  steps: z.array(z.string()),
  nutrition: nutritionSchema.nullable(),
  sources: z.array(z.string()),
  version: z.number().int().nonnegative(),
})

const intakeItemSchema = z.object({
  id: z.string(),
  recipe_id: z.string().nullable(),
  name: z.string(),
  consumed_on: z.iso.date(),
  portion: z.string(),
  origin: z.enum(['recipe', 'outside']),
  nutrition: nutritionSchema,
  version: z.number().int().nonnegative(),
})

const recipePageSchema = z.object({
  recipes_version: z.number().int().nonnegative(),
  items: z.array(recipeItemSchema),
  next_cursor: z.string().nullable(),
})

const intakePageSchema = z.object({
  recipes_version: z.number().int().nonnegative(),
  items: z.array(intakeItemSchema),
  next_cursor: z.string().nullable(),
})

const recordedIntakeSchema = z.object({
  item: intakeItemSchema,
  recipes_version: z.number().int().nonnegative(),
})

const nutrientTotalSchema = z.object({
  value: decimalSchema.nullable(),
  unit: z.string().min(1),
  known_records: z.number().int().nonnegative(),
  unknown_records: z.number().int().nonnegative(),
})

const intakeSummarySchema = z.object({
  recipes_version: z.number().int().nonnegative(),
  scope: z.literal('household'),
  timezone: z.literal('Asia/Shanghai'),
  start: z.iso.date(),
  end: z.iso.date(),
  record_count: z.number().int().nonnegative(),
  outside_count: z.number().int().nonnegative(),
  totals: z.object({
    energy: nutrientTotalSchema,
    protein: nutrientTotalSchema,
    fat: nutrientTotalSchema,
    carbs: nutrientTotalSchema,
    sodium: nutrientTotalSchema,
  }),
  coverage: z.string(),
})

export type RecipePageData = z.infer<typeof recipePageSchema>
export type IntakePageData = z.infer<typeof intakePageSchema>

export function toRecipe(item: RecipePageData['items'][number]): Recipe {
  return {
    id: item.id,
    version: item.version,
    name: item.name,
    createdAt: item.created_at,
    status: item.status,
    mode: item.mode,
    duration: item.duration,
    photo: item.photo_url ?? null,
    description: item.description,
    ingredients: item.ingredients,
    steps: item.steps,
    nutrition: item.nutrition,
    sources: item.sources,
  }
}

export function toIntake(item: IntakePageData['items'][number]): Intake {
  return {
    id: item.id,
    version: item.version,
    recipeId: item.recipe_id,
    name: item.name,
    date: item.consumed_on,
    portion: item.portion,
    origin: item.origin,
    nutrition: item.nutrition,
  }
}

export function readRecipePage(body: unknown): RecipePageData {
  return readApiData(body, recipePageSchema)
}

/**
 * The server matches `q` against the recipe name only. Empty/blank name search
 * and the `all` status are omitted, never sent as empty strings (the API rejects
 * `q` shorter than one character).
 */
export function recipeListParams(
  filters: RecipeFilters,
): Record<string, string> {
  const params: Record<string, string> = {}
  const q = filters.q.trim()
  if (q) params.q = q
  if (filters.status !== 'all') params.status = filters.status
  return params
}

export function readRecipeDetail(body: unknown): Recipe {
  return toRecipe(readApiData(body, recipeItemSchema))
}

export function readIntakePage(body: unknown): IntakePageData {
  return readApiData(body, intakePageSchema)
}

export function readRecordedIntake(body: unknown): Intake {
  return toIntake(readApiData(body, recordedIntakeSchema).item)
}

export function readIntakeSummary(body: unknown): IntakeSummaryView {
  const data = readApiData(body, intakeSummarySchema)
  // Missing counts stay separate: a partial sum is never presented as a total.
  return {
    count: data.record_count,
    energy: data.totals.energy.value,
    protein: data.totals.protein.value,
    fat: data.totals.fat.value,
    carbs: data.totals.carbs.value,
    missingEnergy: data.totals.energy.unknown_records,
  }
}

export function intakePayload(
  input: RecordIntakeInput,
): Record<string, unknown> {
  const nutrient = (value: string) => value.trim() || null
  return {
    recipe_id: input.recipeId,
    name: input.name.trim(),
    consumed_on: input.date,
    portion: input.portion.trim(),
    // Source and basis kind stay server-owned; the browser only states the actual portion.
    nutrition: {
      basis: 'actual_portion',
      energy: nutrient(input.energy),
      protein: nutrient(input.protein),
      fat: nutrient(input.fat),
      carbs: nutrient(input.carbs),
      sodium: nutrient(input.sodium),
    },
  }
}
