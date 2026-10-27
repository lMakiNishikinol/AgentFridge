import { z } from 'zod'

const taskUpdateSchema = z.object({
  task_id: z.string().min(1),
  request_id: z.string().min(1),
  state: z.enum(['queued', 'running', 'waiting_user', 'retryable', 'succeeded', 'failed']),
})

// v0.1 defines snapshot notifications, but not their complete payload fields.
const snapshotUpdateSchema = z.record(z.string(), z.unknown())

export const updatesEventNames = ['task.updated', 'inventory.updated', 'profile.updated'] as const
export type UpdatesEventName = (typeof updatesEventNames)[number]

export type UpdatesEvent =
  | { type: 'task.updated'; data: z.infer<typeof taskUpdateSchema> }
  | { type: 'inventory.updated' | 'profile.updated'; data: Record<string, unknown> }

export function parseUpdatesEvent(type: UpdatesEventName, rawData: string): UpdatesEvent | null {
  let data: unknown
  try {
    data = JSON.parse(rawData)
  } catch {
    return null
  }

  if (type === 'task.updated') {
    const result = taskUpdateSchema.safeParse(data)
    return result.success ? { type, data: result.data } : null
  }

  const result = snapshotUpdateSchema.safeParse(data)
  return result.success ? { type, data: result.data } : null
}
