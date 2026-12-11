import type { QueryClient } from '@tanstack/react-query'
import type { UpdatesEvent } from '../api/updatesEvents.ts'
import { queryKeys } from './queryKeys.ts'

export async function invalidateUpdates(
  client: QueryClient,
  scopeId: string,
  event: UpdatesEvent,
): Promise<void> {
  // foodEvents 是前缀 key：/food-events 页的列表与详情都挂在它下面，
  // 失效前缀即可同时刷新两类查询。
  const keys =
    event.type === 'task.updated'
      ? [
          queryKeys.task(scopeId, event.data.task_id),
          queryKeys.foodEvents(scopeId),
          queryKeys.conversations(scopeId),
          [...queryKeys.scope(scopeId), 'conversation'],
        ]
      : event.type === 'recipes.updated'
        ? [queryKeys.recipes(scopeId), queryKeys.experiments(scopeId)]
        : event.type === 'inventory.updated'
          ? [
              queryKeys.inventory(scopeId),
              queryKeys.foodEvents(scopeId),
              queryKeys.proposals(scopeId),
            ]
          : [queryKeys.profile(scopeId), queryKeys.proposals(scopeId)]

  // Notifications invalidate snapshots; they never overwrite authoritative data.
  await Promise.all(
    keys.map((queryKey) => client.invalidateQueries({ queryKey })),
  )
}
