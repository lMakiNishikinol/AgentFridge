import { useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { createConversationId } from '@/features/chat/utils/conversationId'
import { newOperationKey } from '@/shared/api/operationKey'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { backendChatGateway } from '@/features/chat/api/chatApi'
import { previewChatGateway } from '@/features/chat/preview/previewChatGateway'
import { queryKeys } from '@/shared/query/queryKeys'
import { getTask } from '@/features/tasks/api/taskApi'
import {
  sendErrorMessage,
  sendFailureMessage,
  sendReplyText,
} from '@/features/chat/api/sendProtocol'
import {
  ELAPSED_TICK_MS,
  TASK_POLL_INTERVAL_MS,
  applyTaskStage,
  createPendingSend,
  degradeTaskPolling,
  failPendingSend,
  settlePendingSend,
  visiblePending,
  type PendingSend,
} from '@/features/chat/utils/sendState'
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

interface SendAttempt {
  text: string
  conversationId?: string
  routeId: string
  operationKey: string
}

function taskNotFound(error: unknown): boolean {
  return axios.isAxiosError(error) && error.response?.status === 404
}

/**
 * 发送一条消息：立即插入用户消息与 assistant 占位气泡，POST 在后台跑；
 * 已知任务标识时并行轮询任务接口显示真实阶段，已用秒数每 0.5s 本地刷新。
 */
export function useChatSend(conversationId?: string) {
  const client = useQueryClient()
  const { gateway, scope } = useChatGateway()
  const [pending, setPending] = useState<PendingSend | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [createdId, setCreatedId] = useState<string | null>(null)
  const attempt = useRef<SendAttempt | null>(null)
  const retryable = useRef<SendMessageInput | null>(null)
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  // 切到别的会话即丢弃本轮本地气泡并停止轮询；服务端记录改由会话接口读取。
  useEffect(() => {
    setPending((value) =>
      visiblePending(value, conversationId, createdId) ? value : null,
    )
  }, [conversationId, createdId])

  useEffect(() => {
    if (!pending || pending.settled || pending.status !== 'running') return
    const handle = window.setInterval(() => setNow(Date.now()), ELAPSED_TICK_MS)
    return () => window.clearInterval(handle)
  }, [pending?.key, pending?.settled, pending?.status])

  // 任务阶段只读真实接口；连续 404 达到上限后由状态机退化为「处理中」。
  const taskId = pending?.taskId ?? null
  useEffect(() => {
    if (!taskId || !pending || pending.settled || pending.status !== 'running') return
    const controller = new AbortController()
    let misses = 0
    const poll = async () => {
      try {
        const snapshot = await getTask(taskId, controller.signal)
        if (controller.signal.aborted) return
        setPending((value) => (value ? applyTaskStage(value, snapshot.data.state) : value))
      } catch (error) {
        if (controller.signal.aborted || !taskNotFound(error)) return
        misses += 1
        setPending((value) => (value ? degradeTaskPolling(value, misses) : value))
      }
    }
    void poll()
    const handle = window.setInterval(() => void poll(), TASK_POLL_INTERVAL_MS)
    return () => {
      controller.abort()
      window.clearInterval(handle)
    }
  }, [taskId, pending?.settled, pending?.status])

  const dispatch = async (input: SendMessageInput, current: SendAttempt) => {
    const startedAt = Date.now()
    setNow(startedAt)
    setPending(
      createPendingSend({
        key: current.operationKey,
        text: input.message.trim(),
        startedAt,
        conversationId: current.conversationId,
        taskId: input.taskId ?? null,
      }),
    )
    try {
      const result = await gateway.send({
        ...input,
        conversationId: current.conversationId,
        operationKey: current.operationKey,
      })
      attempt.current = null
      if (result.conversation) {
        const key = queryKeys.conversation(
          scope,
          result.conversation.agent,
          result.conversation.id,
        )
        client.setQueryData(key, result.conversation)
        // 回执已给出这一轮的结果，再拉一次会话确认服务端最终形态（含提案引用）。
        void client.invalidateQueries({ queryKey: key })
        void client.invalidateQueries({ queryKey: queryKeys.conversations(scope) })
        if (mounted.current) setCreatedId(result.conversation.id)
      }
      const failure = result.send ? sendFailureMessage(result.send) : null
      if (failure) {
        retryable.current = {
          ...input,
          conversationId: result.conversation?.id ?? current.conversationId,
        }
        if (mounted.current)
          setPending((value) =>
            value
              ? failPendingSend(value, { code: result.send?.error?.code, message: failure })
              : value,
          )
        return
      }
      retryable.current = null
      if (mounted.current) {
        const reply = result.send ? sendReplyText(result.send) : null
        setPending((value) => (value ? settlePendingSend(value, reply) : value))
      }
    } catch (error) {
      retryable.current = { ...input, conversationId: current.conversationId }
      if (mounted.current)
        setPending((value) =>
          value ? failPendingSend(value, { message: sendErrorMessage(error) }) : value,
        )
    }
  }

  const send = async (input: SendMessageInput) => {
    const existing = attempt.current
    const current: SendAttempt =
      existing && existing.text === input.message && existing.conversationId === input.conversationId
        ? existing
        : {
            text: input.message,
            conversationId: input.conversationId,
            routeId: input.conversationId ?? createConversationId([]),
            operationKey: newOperationKey(),
          }
    attempt.current = current
    await dispatch(input, current)
  }

  // 重试复用同一回合理路，但必须换新的幂等键：旧键会命中已落库的失败回执。
  const retry = () => {
    const target = retryable.current
    if (!target) return
    const routeId =
      attempt.current?.routeId ??
      target.conversationId ??
      createConversationId([])
    const current: SendAttempt = {
      text: target.message,
      conversationId: target.conversationId ?? routeId,
      routeId,
      operationKey: newOperationKey(),
    }
    retryable.current = { ...target, conversationId: current.conversationId }
    void dispatch(target, current)
  }

  return {
    pending,
    now,
    send,
    retry,
    createdId,
    isRunning: Boolean(pending && pending.status === 'running' && !pending.settled),
    canRetry: Boolean(pending?.failure),
  }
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
