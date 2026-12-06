import { z } from 'zod'
import { decimalSchema, nutritionSchema } from '../../../shared/nutrition/nutrition.ts'

export const recipeStatusLabels = {
  accepted: '已接受',
  prepared: '已制作',
  eaten: '已食用',
} as const
export const recipeSchema = z.object({
  id: z.string(),
  name: z.string(),
  createdAt: z.string(),
  status: z.enum(['accepted', 'prepared', 'eaten']),
  mode: z.string(),
  duration: z.string(),
  photo: z.string().nullable(),
  description: z.string(),
  ingredients: z.array(z.string()),
  steps: z.array(z.string()),
  nutrition: nutritionSchema.nullable(),
  sources: z.array(z.string()),
})
export const intakeSchema = z.object({
  id: z.string(),
  recipeId: z.string().nullable(),
  name: z.string(),
  date: z.string(),
  portion: z.string(),
  origin: z.enum(['recipe', 'outside']),
  nutrition: nutritionSchema,
})
export const recipeWorkspaceSchema = z.object({
  recipes: z.array(recipeSchema),
  intakes: z.array(intakeSchema),
})
export type Recipe = z.infer<typeof recipeSchema>
export type Intake = z.infer<typeof intakeSchema>
export type RecipeWorkspace = z.infer<typeof recipeWorkspaceSchema>
export interface RecordIntakeInput {
  recipeId: string | null
  name: string
  date: string
  portion: string
  energy: string
  protein: string
  fat: string
  carbs: string
  sodium: string
}
export interface RecipesGateway {
  read(signal?: AbortSignal): Promise<RecipeWorkspace>
  recordIntake(input: RecordIntakeInput): Promise<Intake>
  /** Whole-range totals; known parts only, matching the page's nutrition contract. */
  summary(range: { start: string; end: string }, signal?: AbortSignal): Promise<IntakeSummaryView>
}
export interface IntakeSummaryView {
  count: number
  energy: string | null
  protein: string | null
  fat: string | null
  carbs: string | null
  missingEnergy: number
}

// Matches the Web contract's DecimalString: up to 10 integer digits, 4 decimals.
export const intakeDecimalSchema = z
  .union([z.literal(''), decimalSchema])
  .refine((value) => value === '' || /^\d{1,10}(?:\.\d{1,4})?$/.test(value), '数值过长或小数位过多，请核对')
