import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { backendChatGateway } from '@/features/chat/api/chatApi'
import { previewChatGateway } from '@/features/chat/preview/previewChatGateway'
import { queryKeys } from '@/shared/query/queryKeys'
import type { SendMessageInput } from '@/features/chat/types/chat'

export function useChatGateway() {
  const { session } = useSession()
  return {
    gateway: session.mode === 'preview' ? previewChatGateway : backendChatGateway,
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
  return useMutation({
    mutationFn: (input: SendMessageInput) => gateway.send(input),
    onSuccess: (conversation) => {
      client.setQueryData(
        queryKeys.conversation(scope, conversation.agent, conversation.id),
        conversation,
      )
      void client.invalidateQueries({ queryKey: queryKeys.conversations(scope) })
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
    onSuccess: () => client.invalidateQueries({ queryKey: queryKeys.conversations(scope) }),
  })
}
