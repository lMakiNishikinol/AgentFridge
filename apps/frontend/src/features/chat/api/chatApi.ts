import { z } from 'zod'
import { http } from '@/shared/api/http'
import { PendingContractError, readApiData } from '@/shared/api/apiResponse'
import type { ChatGateway } from '@/features/chat/types/chat'

import { acceptedSchema, chatRequestSchema } from './chatProtocol'

// W08 business-0.2 reservation; backend route and cloud execution remain disabled.
export async function submitChatRequest(
  input: z.infer<typeof chatRequestSchema>,
  options: { csrfToken: string; idempotencyKey: string },
) {
  const response = await http.post<unknown>('/chat/requests', chatRequestSchema.parse(input), {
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
