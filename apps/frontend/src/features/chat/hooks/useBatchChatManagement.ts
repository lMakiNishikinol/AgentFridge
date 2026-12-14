import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useChatGateway } from '@/features/chat/hooks/useChat'
import type { Conversation } from '@/features/chat/types/chat'
import {
  manageConversations,
  type BatchConversationAction,
} from '@/features/chat/utils/manageConversations'
import { queryKeys } from '@/shared/query/queryKeys'

export function useBatchChatManagement() {
  const { gateway, scope } = useChatGateway()
  const client = useQueryClient()
  const [completed, setCompleted] = useState(0)
  const mutation = useMutation({
    mutationFn: ({
      conversations,
      action,
      folderId,
    }: {
      conversations: Conversation[]
      action: BatchConversationAction
      folderId?: string
    }) => {
      setCompleted(0)
      return manageConversations(
        gateway,
        conversations,
        action,
        folderId,
        setCompleted,
      )
    },
    onSettled: async () => {
      // Refresh once after the batch, including partial success or a stale version.
      await Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.conversations(scope) }),
        client.invalidateQueries({
          queryKey: [...queryKeys.scope(scope), 'conversation'],
        }),
      ])
    },
  })
  return { ...mutation, completed }
}
