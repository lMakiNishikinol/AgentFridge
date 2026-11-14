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
})
export type ChatMessage = z.infer<typeof messageSchema>
export type Conversation = z.infer<typeof conversationSchema>
export interface SendMessageInput {
  agent: 'main'
  conversationId?: string
  message: string
}
export interface ChatGateway {
  list: (signal?: AbortSignal) => Promise<Conversation[]>
  get: (agent: string, id: string, signal?: AbortSignal) => Promise<Conversation | null>
  send: (input: SendMessageInput) => Promise<Conversation>
  pin: (agent: string, id: string) => Promise<void>
}
