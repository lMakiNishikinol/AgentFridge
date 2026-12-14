import type { ChatGateway, Conversation } from '../types/chat.ts'

export type BatchConversationAction = 'delete' | 'move'
export interface BatchConversationResult {
  succeeded: string[]
  failed: { conversation: Conversation; error: unknown }[]
}

/** Each conversation keeps its own version check and management receipt. */
export async function manageConversations(
  gateway: Pick<ChatGateway, 'manage'>,
  conversations: Conversation[],
  action: BatchConversationAction,
  folderId?: string,
  onProgress?: (completed: number) => void,
): Promise<BatchConversationResult> {
  const result: BatchConversationResult = { succeeded: [], failed: [] }
  for (const conversation of conversations) {
    try {
      await gateway.manage(conversation, action, folderId)
      result.succeeded.push(conversation.id)
    } catch (error: unknown) {
      result.failed.push({ conversation, error })
    }
    onProgress?.(result.succeeded.length + result.failed.length)
  }
  return result
}
