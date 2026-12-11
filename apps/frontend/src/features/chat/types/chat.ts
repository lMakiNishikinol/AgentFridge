import { z } from 'zod'

export const messageSchema = z.object({
  id: z.string(),
  role: z.enum(['user', 'assistant']),
  content: z.string(),
  createdAt: z.string(),
})
export const conversationSchema = z.object({
  id: z.string().regex(/^[a-f0-9]{8}$/),
  agent: z.literal('main'),
  title: z.string(),
  updatedAt: z.string(),
  pinned: z.boolean(),
  proposalRefs: z.array(z.string()).optional(),
  folderId: z.string().nullable().optional(),
  archived: z.boolean().optional(),
  deletedAt: z.string().nullable().optional(),
  waitingRequestId: z.string().nullable().optional(),
  messages: z.array(messageSchema),
  backendThreadId: z.string().nullable().default(null),
  taskId: z.string().nullable().optional(),
  // The history service versions pinning; a stale version must surface as 409.
  version: z.number().int().nonnegative().default(0),
})
export type ChatMessage = z.infer<typeof messageSchema>
export type Conversation = z.infer<typeof conversationSchema>
export interface SendMessageInput {
  agent: 'main'
  conversationId?: string
  message: string
  routeId?: string
  operationKey?: string
  /** 已知的当前任务标识（补答轮复用同一任务），用于并行读取真实阶段。 */
  taskId?: string | null
}
/**
 * 一次发送的结果：异步受理时只有回执（state=queued + task_id），会话要等任务
 * 终态后回读；预览网关则直接给会话、没有回执。
 */
export interface SendResult {
  conversation: Conversation | null
  send: import('../api/sendProtocol.ts').MessageSendData | null
  taskId: string | null
}
export interface PinState {
  expectedVersion: number
  pinned: boolean
}
export interface ChatFolder {
  id: string
  name: string
}
export type ConversationAction =
  'archive' | 'unarchive' | 'delete' | 'restore' | 'move'
export interface ChatGateway {
  folders: () => Promise<ChatFolder[]>
  saveFolder: (id: string | null, name: string | null) => Promise<void>
  manage: (
    conversation: Conversation,
    action: ConversationAction,
    folderId?: string | null,
  ) => Promise<void>
  list: (signal?: AbortSignal) => Promise<Conversation[]>
  get: (
    agent: string,
    id: string,
    signal?: AbortSignal,
  ) => Promise<Conversation | null>
  send: (input: SendMessageInput) => Promise<SendResult>
  // Pinning states the exact target; a blind toggle would overwrite another tab's change.
  pin: (agent: string, id: string, state: PinState) => Promise<void>
}
