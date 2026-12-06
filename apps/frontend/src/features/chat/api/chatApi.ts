import axios from 'axios'
import { z } from 'zod'
import { http } from '@/shared/api/http'
import { newOperationKey } from '@/shared/api/operationKey'
import { PendingContractError, readApiData } from '@/shared/api/apiResponse'
import type { ChatGateway, Conversation } from '@/features/chat/types/chat'

import { acceptedSchema, chatRequestSchema } from './chatProtocol'
import {
  conversationSummarySchema,
  readConversationData,
  readConversationPage,
  toConversation,
  type ChatMessageData,
  type ConversationSummaryData,
} from './historyProtocol'

const PAGE_LIMIT = 100
const MAX_PAGES = 10

function validRouteId(id: string): boolean {
  return /^[a-f0-9]{8}$/.test(id)
}

function isNotFound(error: unknown): boolean {
  return axios.isAxiosError(error) && error.response?.status === 404
}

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

export const backendChatGateway: ChatGateway = {
  list: async (signal?: AbortSignal): Promise<Conversation[]> => {
    const summaries: ConversationSummaryData[] = []
    let cursor: string | null = null
    for (let index = 0; index < MAX_PAGES; index += 1) {
      const response = await http.get<unknown>('/chat/conversations', {
        // The page has one user entry point; the internal health namespace is
        // historical and is only read through an explicit `get` address.
        params: { agent: 'main', cursor: cursor ?? undefined, limit: PAGE_LIMIT },
        signal,
      })
      const page = readConversationPage(response.data)
      summaries.push(...page.items)
      cursor = page.next_cursor
      if (!cursor) break
    }
    return summaries
      .map((summary) => toConversation(summary))
      .sort(
        (a, b) => Number(b.pinned) - Number(a.pinned) || b.updatedAt.localeCompare(a.updatedAt),
      )
  },
  get: async (
    agent: string,
    id: string,
    signal?: AbortSignal,
  ): Promise<Conversation | null> => {
    if (agent !== 'main' || !validRouteId(id)) return null
    const path = `/chat/conversations/${agent}/${id}`
    const messages: ChatMessageData[] = []
    let summary: ConversationSummaryData | null = null
    let cursor: string | null = null
    try {
      for (let index = 0; index < MAX_PAGES; index += 1) {
        const response = await http.get<unknown>(path, {
          params: { cursor: cursor ?? undefined, limit: PAGE_LIMIT },
          signal,
        })
        const page = readConversationData(response.data)
        // Every page repeats the conversation summary; keep the first snapshot.
        summary ??= page
        messages.push(...page.messages)
        cursor = page.next_cursor
        if (!cursor) break
      }
      return summary ? toConversation(summary, messages) : null
    } catch (error: unknown) {
      if (isNotFound(error)) return null
      throw error
    }
  },
  send: async () => {
    throw new PendingContractError()
  },
  pin: async (agent, id, state) => {
    if (agent !== 'main' || !validRouteId(id)) throw new PendingContractError()
    const response = await http.post<unknown>(
      `/chat/conversations/${agent}/${id}/pin`,
      { expected_version: state.expectedVersion, pinned: state.pinned },
      { headers: { 'Idempotency-Key': newOperationKey() } },
    )
    readApiData(response.data, conversationSummarySchema)
  },
}
