import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'
import type { Conversation } from '../types/chat.ts'

// W12-style history DTOs: summaries never carry messages, details do.
export const conversationSummarySchema = z.object({
  id: z.string().regex(/^[a-f0-9]{8}$/),
  backend_thread_id: z.string().min(1),
  agent: z.enum(['main', 'health']),
  title: z.string(),
  updated_at: z.iso.datetime({ offset: true }),
  pinned: z.boolean(),
  proposal_refs: z.array(z.string()).optional(),
  folder_id: z.string().nullable().optional(),
  archived: z.boolean().optional(),
  deleted_at: z.string().nullable().optional(),
  version: z.number().int().nonnegative(),
  task_id: z.string().nullable(),
})

export const conversationPageSchema = z.object({
  items: z.array(conversationSummarySchema),
  next_cursor: z.string().nullable(),
})

export const messageSchema = z.object({
  id: z.string(),
  role: z.enum(['user', 'assistant']),
  content: z.string(),
  created_at: z.iso.datetime({ offset: true }),
})

export const conversationDataSchema = conversationSummarySchema.extend({
  waiting_request_id: z.string().nullable().optional(),
  messages: z.array(messageSchema),
  next_cursor: z.string().nullable(),
})

export type ConversationSummaryData = z.infer<typeof conversationSummarySchema>
export type ChatMessageData = z.infer<typeof messageSchema>
export type ConversationPageData = z.infer<typeof conversationPageSchema>
export type ConversationData = z.infer<typeof conversationDataSchema>

export function readConversationPage(body: unknown): ConversationPageData {
  return readApiData(body, conversationPageSchema)
}

export function readConversationSummary(
  body: unknown,
): ConversationSummaryData {
  return readApiData(body, conversationSummarySchema)
}

export function readConversationData(body: unknown): ConversationData {
  return readApiData(body, conversationDataSchema)
}

export function toConversation(
  summary: ConversationSummaryData,
  messages: ChatMessageData[] = [],
): Conversation {
  // The page exposes one user entry point; an internal health record may be
  // read through its own address but never rendered as a main conversation.
  if (summary.agent !== 'main') throw new Error('UNSUPPORTED_CHAT_AGENT')
  return {
    id: summary.id,
    agent: 'main',
    title: summary.title,
    updatedAt: summary.updated_at,
    pinned: summary.pinned,
    proposalRefs: summary.proposal_refs ?? [],
    folderId: summary.folder_id,
    archived: summary.archived,
    deletedAt: summary.deleted_at,
    waitingRequestId:
      'waiting_request_id' in summary
        ? (summary as ConversationData).waiting_request_id
        : undefined,
    messages: messages.map((message) => ({
      id: message.id,
      role: message.role,
      content: message.content,
      createdAt: message.created_at,
    })),
    backendThreadId: summary.backend_thread_id,
    taskId: summary.task_id,
    version: summary.version,
  }
}
