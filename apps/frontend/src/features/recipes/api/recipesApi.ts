import { z } from 'zod'
import { readApiData, ApiResponseError } from '@/shared/api/apiResponse'
import { http } from '@/shared/api/http'
import { newOperationKey } from '@/shared/api/operationKey'
import { businessDate } from '@/shared/utils/businessTime'
import type { RecipesGateway } from '@/features/recipes/types/recipes'
import {
  intakePayload,
  readIntakePage,
  readIntakeSummary,
  readRecipePage,
  readRecordedIntake,
  toIntake,
  toRecipe,
} from '@/features/recipes/api/recipesProtocol'

const PAGE_LIMIT = 100
// Bounded paging keeps one render from unbounded history reads; a single family
// cannot exceed this in practice, and SSE invalidation refreshes the workspace.

interface Page<T> {
  items: T[]
  next_cursor: string | null
  recipes_version: number
}

async function collectPages<T>(
  path: string,
  params: Record<string, string>,
  read: (body: unknown) => Page<T>,
  signal?: AbortSignal,
): Promise<T[]> {
  const items: T[] = []
  let cursor: string | null = null
  let version: number | null = null
  do {
    const response = await http.get<unknown>(path, {
      params: { ...params, cursor: cursor ?? undefined, limit: PAGE_LIMIT },
      signal,
    })
    const page = read(response.data)
    // A version bump between pages means a write landed mid-read; the mixed
    // snapshot is dropped and the next read (after invalidation) starts over.
    if (version !== null && page.recipes_version !== version)
      throw new ApiResponseError('VERSION_CONFLICT', '')
    version = page.recipes_version
    items.push(...page.items)
    cursor = page.next_cursor
  } while (cursor)
  return items
}

// The page offers today/seven days; the contract allows at most 93 days, so the
// widest legal intake window is read once and filtered in the view.
function intakeWindow() {
  return {
    start: businessDate(new Date(Date.now() - 92 * 86_400_000)),
    end: businessDate(),
  }
}

export const backendRecipesGateway: RecipesGateway = {
  changeRecipe: async ({ recipe, deleting, name, description, reason, status }) => {
    const response = await http.post<unknown>(
      `/recipes/${encodeURIComponent(recipe.id)}/${deleting ? 'deletion' : 'corrections'}`,
      {
        expected_version: recipe.version ?? 0,
        reason,
        ...(!deleting
          ? {
              name: name ?? recipe.name,
              description: description ?? recipe.description,
                ...(status ? { status } : {}),
            }
          : {}),
      },
      { headers: { 'Idempotency-Key': newOperationKey() } },
    )
    readApiData(
      response.data,
      z.object({ deleted: z.boolean(), recipes_version: z.number() }),
    )
  },
  changeIntake: async ({ intake, deleting, input, reason }) => {
    const response = await http.post<unknown>(
      `/intakes/${encodeURIComponent(intake.id)}/${deleting ? 'deletion' : 'corrections'}`,
      {
        ...(!deleting && input ? intakePayload(input) : {}),
        expected_version: intake.version ?? 0,
        reason,
      },
      { headers: { 'Idempotency-Key': newOperationKey() } },
    )
    readApiData(
      response.data,
      z.object({ deleted: z.boolean(), recipes_version: z.number() }),
    )
  },
  exportRecords: async (range) => {
    const [recipes, intakes] = await Promise.all([
      collectPages('/recipes/export', {}, readRecipePage),
      collectPages('/intakes', range, readIntakePage),
    ])
    return {
      recipes: recipes
        .map(toRecipe)
        .filter(
          (item) =>
            businessDate(item.createdAt) >= range.start &&
            businessDate(item.createdAt) <= range.end,
        ),
      intakes: intakes.map(toIntake),
    }
  },
  read: async (signal) => {
    const [recipes, intakes] = await Promise.all([
      collectPages('/recipes', {}, readRecipePage, signal),
      collectPages('/intakes', intakeWindow(), readIntakePage, signal),
    ])
    return { recipes: recipes.map(toRecipe), intakes: intakes.map(toIntake) }
  },
  recordIntake: async (input) => {
    const response = await http.post<unknown>(
      '/intakes',
      intakePayload(input),
      {
        headers: { 'Idempotency-Key': newOperationKey() },
      },
    )
    return readRecordedIntake(response.data)
  },
  summary: async (range, signal) => {
    // Whole-range totals come from the server; the loaded pages are not a sample.
    const response = await http.get<unknown>('/intakes/summary', {
      params: range,
      signal,
    })
    return readIntakeSummary(response.data)
  },
}
