import { http } from '@/shared/api/http'
import { readTaskResponse } from './taskProtocol'

export async function getTask(taskId: string, signal?: AbortSignal) {
  const response = await http.get<unknown>(`/tasks/${encodeURIComponent(taskId)}`, { signal })
  return readTaskResponse(response.data)
}
