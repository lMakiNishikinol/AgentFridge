import { useRef } from 'react'
import { createConversationId } from '@/features/chat/utils/conversationId'
import { newOperationKey } from '@/shared/api/operationKey'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { backendChatGateway } from '@/features/chat/api/chatApi'
import { previewChatGateway } from '@/features/chat/preview/previewChatGateway'
import { queryKeys } from '@/shared/query/queryKeys'
import type { SendMessageInput } from '@/features/chat/types/chat'

export function useChatGateway() {
  const { session } = useSession()
  return {
    gateway:
      session.mode === 'preview' ? previewChatGateway : backendChatGateway,
    scope: session.mode === 'preview' ? 'preview' : 'household',
  }
}

export function useConversations() {
  const { gateway, scope } = useChatGateway()
  return useQuery({
    queryKey: queryKeys.conversations(scope),
    queryFn: ({ signal }) => gateway.list(signal),
    retry: false,
  })
}

export function useConversation(agent: string, id?: string) {
  const { gateway, scope } = useChatGateway()
  return useQuery({
    queryKey: queryKeys.conversation(scope, agent, id ?? ''),
    queryFn: ({ signal }) => gateway.get(agent, id!, signal),
    enabled: Boolean(id),
    retry: false,
  })
}

export function useSendMessage() {
  const client = useQueryClient()
  const { gateway, scope } = useChatGateway()
  const attempt = useRef<{
    text: string
    conversationId?: string
    routeId: string
    operationKey: string
  } | null>(null)
  return useMutation({
    mutationFn: (input: SendMessageInput) => {
      if (
        !attempt.current ||
        attempt.current.text !== input.message ||
        attempt.current.conversationId !== input.conversationId
      ) {
        attempt.current = {
          text: input.message,
          conversationId: input.conversationId,
          routeId: input.conversationId ?? createConversationId([]),
          operationKey: newOperationKey(),
        }
      }
      return gateway.send({ ...input, ...attempt.current })
    },
    onSuccess: (conversation) => {
      attempt.current = null
      client.setQueryData(
        queryKeys.conversation(scope, conversation.agent, conversation.id),
        conversation,
      )
      void client.invalidateQueries({
        queryKey: queryKeys.conversations(scope),
      })
    },
  })
}

export function usePinConversation() {
  const client = useQueryClient()
  const { gateway, scope } = useChatGateway()
  return useMutation({
    mutationFn: ({
      agent,
      id,
      expectedVersion,
      pinned,
    }: {
      agent: string
      id: string
      expectedVersion: number
      pinned: boolean
    }) => gateway.pin(agent, id, { expectedVersion, pinned }),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.conversations(scope) }),
  })
}

export function useChatManagement() {
  const { gateway, scope } = useChatGateway()
  const client = useQueryClient()
  const folders = useQuery({
    queryKey: [...queryKeys.scope(scope), 'chatFolders'],
    queryFn: () => gateway.folders(),
  })
  const refresh = async () => {
    await Promise.all([
      client.invalidateQueries({ queryKey: queryKeys.conversations(scope) }),
      client.invalidateQueries({
        queryKey: [...queryKeys.scope(scope), 'chatFolders'],
      }),
    ])
    await client.invalidateQueries({
      queryKey: [...queryKeys.scope(scope), 'conversation'],
    })
  }
  const manage = useMutation({
    mutationFn: ({
      conversation,
      action,
      folderId,
    }: {
      conversation: import('../types/chat').Conversation
      action: import('../types/chat').ConversationAction
      folderId?: string | null
    }) => gateway.manage(conversation, action, folderId),
    onSuccess: refresh,
  })
  const saveFolder = useMutation({
    mutationFn: ({ id, name }: { id: string | null; name: string | null }) =>
      gateway.saveFolder(id, name),
    onSuccess: refresh,
  })
  return { folders, manage, saveFolder }
}
