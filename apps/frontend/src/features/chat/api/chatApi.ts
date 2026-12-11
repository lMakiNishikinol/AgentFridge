import { createConversationId } from '@/features/chat/utils/conversationId'
import axios from 'axios'
import { z } from 'zod'
import { http } from '@/shared/api/http'
import { newOperationKey } from '@/shared/api/operationKey'
import { readApiData } from '@/shared/api/apiResponse'
import type { ChatGateway, Conversation } from '@/features/chat/types/chat'

import {
  conversationSummarySchema,
  readConversationData,
  readConversationPage,
  toConversation,
  type ChatMessageData,
  type ConversationSummaryData,
} from './historyProtocol'

const PAGE_LIMIT = 100

function validRouteId(id: string): boolean {
  return /^[a-f0-9]{8}$/.test(id)
}

function isNotFound(error: unknown): boolean {
  return axios.isAxiosError(error) && error.response?.status === 404
}

export const backendChatGateway: ChatGateway = {
  folders: async () =>
    readApiData(
      (await http.get<unknown>('/chat/folders')).data,
      z.array(z.object({ id: z.string(), name: z.string() })),
    ),
  saveFolder: async (id, name) => {
    const config = { headers: { 'Idempotency-Key': newOperationKey() } }
    const path = id
      ? `/chat/folders/${encodeURIComponent(id)}`
      : '/chat/folders'
    const result =
      name === null
        ? await http.delete<unknown>(path, config)
        : id
          ? await http.put<unknown>(path, { name }, config)
          : await http.post<unknown>(path, { name }, config)
    readApiData(result.data, z.object({ id: z.string() }))
  },
  manage: async (conversation, action, folderId) => {
    const response = await http.post<unknown>(
      `/chat/conversations/main/${conversation.id}/management`,
      {
        expected_version: conversation.version,
        action,
        folder_id: folderId ?? null,
      },
      { headers: { 'Idempotency-Key': newOperationKey() } },
    )
    readApiData(response.data, conversationSummarySchema)
  },
  list: async (signal?: AbortSignal): Promise<Conversation[]> => {
    const summaries: ConversationSummaryData[] = []
    let cursor: string | null = null
    do {
      const response = await http.get<unknown>('/chat/conversations', {
        // The page has one user entry point; the internal health namespace is
        // historical and is only read through an explicit `get` address.
        params: {
          agent: 'main',
          view: 'all',
          cursor: cursor ?? undefined,
          limit: PAGE_LIMIT,
        },
        signal,
      })
      const page = readConversationPage(response.data)
      summaries.push(...page.items)
      cursor = page.next_cursor
    } while (cursor)
    return summaries
      .map((summary) => toConversation(summary))
      .sort(
        (a, b) =>
          Number(b.pinned) - Number(a.pinned) ||
          b.updatedAt.localeCompare(a.updatedAt),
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
      do {
        const response = await http.get<unknown>(path, {
          params: { cursor: cursor ?? undefined, limit: PAGE_LIMIT },
          signal,
        })
        const page = readConversationData(response.data)
        // Every page repeats the conversation summary; keep the first snapshot.
        summary ??= page
        messages.push(...page.messages)
        cursor = page.next_cursor
      } while (cursor)
      return summary ? toConversation(summary, messages) : null
    } catch (error: unknown) {
      if (isNotFound(error)) return null
      throw error
    }
  },
  send: async (input) => {
    const id = input.conversationId ?? input.routeId ?? createConversationId([])
    const previous = input.conversationId
      ? await backendChatGateway.get('main', id)
      : null
    const response = await http.post<unknown>(
      `/chat/conversations/main/${id}/messages`,
      {
        text: input.message,
        reply_to_request_id: previous?.waitingRequestId ?? null,
      },
      {
        headers: { 'Idempotency-Key': input.operationKey ?? newOperationKey() },
        timeout: 610_000,
      },
    )
    readApiData(
      response.data,
      z.object({
        request_id: z.string(),
        state: z.enum(['succeeded', 'needs_input', 'failed']),
      }),
    )
    const conversation = await backendChatGateway.get('main', id)
    if (!conversation) throw new Error('CONVERSATION_NOT_FOUND')
    return conversation
  },
  pin: async (agent, id, state) => {
    if (agent !== 'main' || !validRouteId(id))
      throw new Error('INVALID_CONVERSATION')
    const response = await http.post<unknown>(
      `/chat/conversations/${agent}/${id}/pin`,
      { expected_version: state.expectedVersion, pinned: state.pinned },
      { headers: { 'Idempotency-Key': newOperationKey() } },
    )
    readApiData(response.data, conversationSummarySchema)
  },
}
