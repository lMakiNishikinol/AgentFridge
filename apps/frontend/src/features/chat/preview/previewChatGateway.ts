import { z } from 'zod'
import {
  conversationSchema,
  type ChatGateway,
  type ChatFolder,
  type Conversation,
} from '../types/chat.ts'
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
      const result = z.array(z.unknown()).safeParse(JSON.parse(raw))
      if (result.success) {
        const conversations = result.data.flatMap((entry) => {
          const parsed = conversationSchema.safeParse(entry)
          return parsed.success ? [parsed.data] : []
        })
        // Remove obsolete demo routes without discarding valid main conversations.
        if (conversations.length !== result.data.length) {
          writeSessionValue(previewHistoryKey, JSON.stringify(conversations))
        }
        return conversations
      }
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

function folders(): ChatFolder[] {
  try {
    return z
      .array(z.object({ id: z.string(), name: z.string() }))
      .parse(
        JSON.parse(readSessionValue('agentfridge.preview.chatFolders') ?? '[]'),
      )
  } catch {
    return []
  }
}
export const previewChatGateway: ChatGateway = {
  folders: async () => folders(),
  saveFolder: async (id, name) => {
    const list = folders().filter((f) => f.id !== id)
    if (name !== null) list.push({ id: id ?? crypto.randomUUID(), name })
    else {
      const chats = read()
      chats.forEach((chat) => {
        if (chat.folderId === id) chat.folderId = null
      })
      save(chats)
    }
    writeSessionValue('agentfridge.preview.chatFolders', JSON.stringify(list))
  },
  manage: async (conversation, action, folderId) => {
    const chats = read()
    const row = chats.find((chat) => chat.id === conversation.id)
    if (!row) return
    if (action === 'archive' || action === 'unarchive')
      row.archived = action === 'archive'
    if (action === 'delete' || action === 'restore')
      row.deletedAt = action === 'delete' ? new Date().toISOString() : null
    if (action === 'move') row.folderId = folderId ?? null
    row.version += 1
    save(chats)
  },
  list: async () =>
    read().sort(
      (a, b) =>
        Number(b.pinned) - Number(a.pinned) ||
        b.updatedAt.localeCompare(a.updatedAt),
    ),
  get: async (agent, id) =>
    read().find((entry) => entry.agent === agent && entry.id === id) ?? null,
  send: async ({ agent, conversationId, message }) => {
    if (agent !== 'main') throw new Error('UNSUPPORTED_CHAT_AGENT')
    const conversations = read()
    let conversation = conversationId
      ? conversations.find(
          (entry) => entry.id === conversationId && entry.agent === agent,
        )
      : undefined
    if (conversationId && !conversation)
      throw new Error('CONVERSATION_NOT_FOUND')
    if (!conversation) {
      conversation = {
        id: createConversationId(conversations.map((entry) => entry.id)),
        agent,
        title: [...message.trim()].slice(0, 24).join(''),
        updatedAt: new Date().toISOString(),
        pinned: false,
        messages: [],
        backendThreadId: null,
        version: 0,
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
        '收到，我们可以从这一餐开始。你可以继续补充食材、人数或饮食需求。\n\n当前是界面预览，这条回复未读取真实库存或健康画像，也没有调用云端助手。',
    })
    conversation.updatedAt = now
    save(conversations)
    return { conversation, send: null, taskId: null }
  },
  pin: async (agent, id, state) => {
    const conversations = read()
    const conversation = conversations.find(
      (entry) => entry.id === id && entry.agent === agent,
    )
    if (!conversation) return
    if (conversation.version !== state.expectedVersion)
      throw new Error('PREVIEW_VERSION_CONFLICT')
    if (conversation.pinned !== state.pinned) {
      conversation.pinned = state.pinned
      conversation.version += 1
      save(conversations)
    }
  },
}
