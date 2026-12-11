import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { backendRecipesGateway } from '@/features/recipes/api/recipesApi'
import { isNotFoundError } from '@/shared/api/apiResponse'
import type {
  Recipe,
  RecipeFilters,
  RecordIntakeInput,
  RecipeChange,
  IntakeChange,
} from '@/features/recipes/types/recipes'
import { queryKeys } from '@/shared/query/queryKeys'

/** Shared preview/api selection for every recipes query below. */
export function useRecipesGateway() {
  const { session } = useSession()
  const preview = import.meta.env.DEV && session.mode === 'preview'
  const scope = preview ? 'preview' : 'household'
  const gateway = async () =>
    preview
      ? (await import('@/features/recipes/preview/previewRecipes'))
          .previewRecipesGateway
      : backendRecipesGateway
  return { session, preview, scope, gateway }
}

export function useRecipes(
  range: { start: string; end: string },
  filters: RecipeFilters,
) {
  const { session, preview, scope, gateway } = useRecipesGateway()
  const client = useQueryClient()
  const records = useQuery({
    queryKey: queryKeys.recipes(scope),
    queryFn: async ({ signal }) => (await gateway()).read(signal),
    enabled: session.authenticated,
    retry: false,
  })
  const summary = useQuery({
    // Nested under the recipes prefix so recipes.updated invalidates it too.
    queryKey: [...queryKeys.recipes(scope), 'summary', range.start, range.end],
    queryFn: async ({ signal }) => (await gateway()).summary(range, signal),
    enabled: session.authenticated,
    retry: false,
  })
  const list = useQuery({
    // q/status are part of the key, so a filter change starts a new cursor walk
    // (the page is re-read from its first page, never from the old cursor).
    queryKey: queryKeys.recipeList(scope, filters.q, filters.status),
    queryFn: async ({ signal }) => (await gateway()).list(filters, signal),
    enabled: session.authenticated,
    retry: false,
  })
  const recordIntake = useMutation({
    gcTime: 0,
    mutationFn: async (input: RecordIntakeInput) =>
      (await gateway()).recordIntake(input),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.recipes(scope) }),
  })
  const refresh = () =>
    client.invalidateQueries({ queryKey: queryKeys.recipes(scope) })
  const refreshList = () =>
    client.invalidateQueries({ queryKey: queryKeys.recipeListRoot(scope) })
  const changeRecipe = useMutation({
    mutationFn: async (input: RecipeChange) =>
      (await gateway()).changeRecipe(input),
    onSuccess: refresh,
  })
  const changeIntake = useMutation({
    mutationFn: async (input: IntakeChange) =>
      (await gateway()).changeIntake(input),
    onSuccess: refresh,
  })
  const exportRecords = useMutation({
    mutationFn: async () => (await gateway()).exportRecords(range),
  })
  return {
    records,
    summary,
    list,
    recordIntake,
    changeRecipe,
    changeIntake,
    exportRecords,
    refreshList,
    preview,
  }
}

/**
 * Authoritative recipe for the details dialog. The list row in the open dialog
 * only fills the first paint; this request always runs on open and its result
 * wins. A 404 means the recipe was deleted elsewhere.
 */
export function useRecipeDetail(recipe: Recipe) {
  const { session, preview, scope, gateway } = useRecipesGateway()
  const query = useQuery({
    staleTime: 0,
    queryKey: queryKeys.recipe(scope, recipe.id),
    queryFn: async ({ signal }) => (await gateway()).getRecipe(recipe.id, signal),
    enabled: session.authenticated,
    retry: false,
  })
  return {
    preview,
    recipe: query.data ?? recipe,
    pending: session.authenticated && query.isPending,
    error: query.error,
    notFound: isNotFoundError(query.error),
    refetch: query.refetch,
  }
}
