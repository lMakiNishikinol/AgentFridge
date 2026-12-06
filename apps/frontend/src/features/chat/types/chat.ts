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
}
export interface PinState {
  expectedVersion: number
  pinned: boolean
}
export interface ChatGateway {
  list: (signal?: AbortSignal) => Promise<Conversation[]>
  get: (agent: string, id: string, signal?: AbortSignal) => Promise<Conversation | null>
  send: (input: SendMessageInput) => Promise<Conversation>
  // Pinning states the exact target; a blind toggle would overwrite another tab's change.
  pin: (agent: string, id: string, state: PinState) => Promise<void>
}
