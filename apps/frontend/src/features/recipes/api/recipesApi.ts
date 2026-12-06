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
const MAX_PAGES = 10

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
  for (let index = 0; index < MAX_PAGES; index += 1) {
    const response = await http.get<unknown>(path, {
      params: { ...params, cursor: cursor ?? undefined, limit: PAGE_LIMIT },
      signal,
    })
    const page = read(response.data)
    // A version bump between pages means a write landed mid-read; the mixed
    // snapshot is dropped and the next read (after invalidation) starts over.
    if (version !== null && page.recipes_version !== version) break
    version = page.recipes_version
    items.push(...page.items)
    cursor = page.next_cursor
    if (!cursor) break
  }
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
  read: async (signal) => {
    const [recipes, intakes] = await Promise.all([
      collectPages('/recipes', {}, readRecipePage, signal),
      collectPages('/intakes', intakeWindow(), readIntakePage, signal),
    ])
    return { recipes: recipes.map(toRecipe), intakes: intakes.map(toIntake) }
  },
  recordIntake: async (input) => {
    const response = await http.post<unknown>('/intakes', intakePayload(input), {
      headers: { 'Idempotency-Key': newOperationKey() },
    })
    return readRecordedIntake(response.data)
  },
  summary: async (range, signal) => {
    // Whole-range totals come from the server; the loaded pages are not a sample.
    const response = await http.get<unknown>('/intakes/summary', { params: range, signal })
    return readIntakeSummary(response.data)
  },
}
