import { z } from 'zod'
import { http } from '@/shared/api/http'
import { readApiData } from '@/shared/api/apiResponse'

const occasionSchema = z.object({
  id: z.string(),
  occurred_on: z.iso.date().nullable(),
  preparation_id: z.string().nullable(),
  version: z.number().int().nonnegative(),
})
export type MealOccasion = z.infer<typeof occasionSchema>

export async function listMealOccasions(
  recipeId: string,
  signal?: AbortSignal,
) {
  const response = await http.get<unknown>('/meal-occasions', {
    params: { recipe_id: recipeId },
    signal,
  })
  return readApiData(response.data, z.array(occasionSchema))
}

export async function createMealOccasion(
  recipeId: string,
  date: string | null,
  preparationFrom: string | null,
  key: string,
) {
  const response = await http.post<unknown>(
    '/meal-occasions',
    {
      recipe_id: recipeId,
      occurred_on: date,
      preparation_from: preparationFrom,
    },
    { headers: { 'Idempotency-Key': key } },
  )
  return readApiData(response.data, occasionSchema)
}

export async function recordMealActivity(
  meal: MealOccasion,
  activity: Record<string, unknown>,
  key: string,
) {
  const response = await http.post<unknown>(
    '/meal-occasions/' + encodeURIComponent(meal.id) + '/activities',
    { ...activity, expected_version: meal.version },
    { headers: { 'Idempotency-Key': key } },
  )
  return readApiData(response.data, z.object({ occasion: occasionSchema }))
    .occasion
}

export async function correctMealOccasion(
  meal: MealOccasion,
  date: string | null,
  key: string,
) {
  const response = await http.post<unknown>(
    `/meal-occasions/${encodeURIComponent(meal.id)}/corrections`,
    { expected_version: meal.version, occurred_on: date },
    { headers: { 'Idempotency-Key': key } },
  )
  return readApiData(response.data, z.object({ occasion: occasionSchema }))
    .occasion
}
export async function deleteMealOccasion(meal: MealOccasion, key: string) {
  const response = await http.post<unknown>(
    `/meal-occasions/${encodeURIComponent(meal.id)}/deletion`,
    { expected_version: meal.version },
    { headers: { 'Idempotency-Key': key } },
  )
  return readApiData(
    response.data,
    z.object({ occasion: occasionSchema, deleted: z.literal(true) }),
  ).occasion
}
