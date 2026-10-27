import { z } from 'zod'
import { conversationSchema, type ChatGateway, type Conversation } from '../types/chat.ts'
import { createConversationId } from '../utils/conversationId.ts'
import { makePreviewConversations } from './previewConversations.ts'
import {
  previewHistoryKey,
  readSessionValue,
  writeSessionValue,
} from '../../../shared/utils/previewStorage.ts'

let memory: Conversation[] | null = null

function read(): Conversation[] {
  const raw = readSessionValue(previewHistoryKey)
  if (raw) {
    try {
      const result = z.array(conversationSchema).safeParse(JSON.parse(raw))
      if (result.success) return result.data
    } catch {
      /* Discard malformed preview storage rather than trusting it. */
    }
  }
  return memory ?? makePreviewConversations()
}

function save(conversations: Conversation[]) {
  memory = structuredClone(conversations)
  writeSessionValue(previewHistoryKey, JSON.stringify(conversations))
}

export function resetPreviewConversations(): void {
  memory = null
}

export const previewChatGateway: ChatGateway = {
  list: async () =>
    read().sort(
      (a, b) => Number(b.pinned) - Number(a.pinned) || b.updatedAt.localeCompare(a.updatedAt),
    ),
  get: async (agent, id) =>
    read().find((entry) => entry.agent === agent && entry.id === id) ?? null,
  send: async ({ agent, conversationId, message }) => {
    const conversations = read()
    let conversation = conversationId
      ? conversations.find((entry) => entry.id === conversationId && entry.agent === agent)
      : undefined
    if (conversationId && !conversation) throw new Error('CONVERSATION_NOT_FOUND')
    if (!conversation) {
      conversation = {
        id: createConversationId(conversations.map((entry) => entry.id)),
        agent,
        title: [...message.trim()].slice(0, 24).join(''),
        updatedAt: new Date().toISOString(),
        pinned: false,
        messages: [],
        backendThreadId: null,
      }
      conversations.unshift(conversation)
    }
    const now = new Date().toISOString()
    conversation.messages.push({
      id: crypto.randomUUID(),
      role: 'user',
      content: message.trim(),
      createdAt: now,
    })
    conversation.messages.push({
      id: crypto.randomUUID(),
      role: 'assistant',
      createdAt: now,
      content:
        agent === 'health'
          ? '我会先了解你的饮食偏好，再结合家庭健康资料一起讨论。\n\n当前是界面预览，这条回复未读取真实健康数据，也不构成健康建议。'
          : '收到，我们可以从这一餐开始。你可以继续补充食材、人数或口味偏好。\n\n当前是界面预览，这条回复未读取真实库存，也没有调用云端助手。',
    })
    conversation.updatedAt = now
    save(conversations)
    return conversation
  },
  pin: async (agent, id) => {
    const conversations = read()
    const conversation = conversations.find((entry) => entry.id === id && entry.agent === agent)
    if (conversation) {
      conversation.pinned = !conversation.pinned
      save(conversations)
    }
  },
}
