import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { backendRecipesGateway } from '@/features/recipes/api/recipesApi'
import type {
  RecordIntakeInput,
  RecipeChange,
  IntakeChange,
} from '@/features/recipes/types/recipes'
import { queryKeys } from '@/shared/query/queryKeys'

export function useRecipes(range: { start: string; end: string }) {
  const { session } = useSession()
  const preview = import.meta.env.DEV && session.mode === 'preview'
  const scope = preview ? 'preview' : 'household'
  const client = useQueryClient()
  const gateway = async () =>
    preview
      ? (await import('@/features/recipes/preview/previewRecipes'))
          .previewRecipesGateway
      : backendRecipesGateway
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
  const recordIntake = useMutation({
    gcTime: 0,
    mutationFn: async (input: RecordIntakeInput) =>
      (await gateway()).recordIntake(input),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.recipes(scope) }),
  })
  const refresh = () =>
    client.invalidateQueries({ queryKey: queryKeys.recipes(scope) })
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
    recordIntake,
    changeRecipe,
    changeIntake,
    exportRecords,
    preview,
  }
}
