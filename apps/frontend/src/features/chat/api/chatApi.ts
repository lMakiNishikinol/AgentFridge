import { z } from 'zod'
import { http } from '@/shared/api/http'
import { PendingContractError, readApiData } from '@/shared/api/apiResponse'
import type { ChatGateway } from '@/features/chat/types/chat'

const acceptedSchema = z.object({
  request_id: z.string(),
  thread_id: z.string(),
  task_id: z.string(),
  state: z.string(),
})

// W08 transport is ready; mapping an agent and an 8-character UI ID needs an agreed server contract.
export async function submitChatRequest(
  input: { query: string; thread_id: string | null; reply_to_request_id: string | null },
  options: { csrfToken: string; idempotencyKey: string },
) {
  const response = await http.post<unknown>('/chat/requests', input, {
    headers: { 'X-CSRF-Token': options.csrfToken, 'Idempotency-Key': options.idempotencyKey },
  })
  return readApiData(response.data, acceptedSchema)
}

// No fabricated history URLs or silently ignored agent selections.
export const backendChatGateway: ChatGateway = {
  list: async () => {
    throw new PendingContractError()
  },
  get: async () => {
    throw new PendingContractError()
  },
  send: async () => {
    throw new PendingContractError()
  },
  pin: async () => {
    throw new PendingContractError()
  },
}
