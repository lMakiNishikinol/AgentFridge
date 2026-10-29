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
}

export const intakeDecimalSchema = z
  .union([z.literal(''), decimalSchema])
  .refine((value) => value.length <= 14, '数值过长，请核对')
