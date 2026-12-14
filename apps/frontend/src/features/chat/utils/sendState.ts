import type { ChatMessage, Conversation } from '../types/chat.ts'
import { taskStateLabels } from '../../tasks/api/taskProtocol.ts'

// 一回合发送的本地状态机：乐观消息、占位气泡、任务阶段与失败/完成。
// 这里只有纯函数，页面与 hook 只负责驱动，便于单测覆盖状态迁移。
export type TaskStage = keyof typeof taskStateLabels

export const SEND_HINT = '云端编排中，通常 10–60 秒。'
export const DEGRADED_LABEL = '处理中'
export const TASK_POLL_INTERVAL_MS = 1_200
export const ELAPSED_TICK_MS = 500
export const TASK_NOT_FOUND_LIMIT = 3

export interface SendFailure {
  code?: string
  message: string
}

export interface PendingSend {
  /** 本轮 operationKey，同时用于生成稳定的乐观消息 id。 */
  key: string
  text: string
  conversationId?: string
  startedAt: number
  userMessageId: string
  replyMessageId: string
  taskId: string | null
  stage: TaskStage | null
  taskMisses: number
  status: 'running' | 'failed'
  /** 已拿到服务端回执；之后的线程以会话数据为准。 */
  settled: boolean
  reply: string | null
  failure: SendFailure | null
}

export interface PendingBubble {
  status: 'running' | 'failed'
  stageLabel: string | null
  elapsedSeconds: number
  hint: string
  errorMessage: string | null
  canRetry: boolean
  degraded: boolean
}

export interface ThreadMessage extends ChatMessage {
  pending?: PendingBubble
}

export function createPendingSend(input: {
  key: string
  text: string
  startedAt: number
  conversationId?: string
  taskId?: string | null
  stage?: TaskStage | null
}): PendingSend {
  return {
    key: input.key,
    text: input.text,
    conversationId: input.conversationId,
    startedAt: input.startedAt,
    // 稳定 id：重复渲染、请求返回后替换都靠它去重，不会重复插入消息。
    userMessageId: `optimistic-user-${input.key}`,
    replyMessageId: `optimistic-assistant-${input.key}`,
    taskId: input.taskId ?? null,
    stage: input.stage ?? null,
    taskMisses: 0,
    status: 'running',
    settled: false,
    reply: null,
    failure: null,
  }
}

export function elapsedSeconds(pending: PendingSend, now: number): number {
  return Math.max(0, Math.floor((now - pending.startedAt) / 1_000))
}

/** 真实阶段只来自任务接口；未知阶段保持原值，不编造。 */
export function applyTaskStage(pending: PendingSend, stage: string): PendingSend {
  if (!(stage in taskStateLabels)) return pending
  const next = stage as TaskStage
  if (pending.stage === next && pending.taskMisses === 0) return pending
  return { ...pending, stage: next, taskMisses: 0 }
}

/** 任务接口连续 404：退化为只显示「处理中（已 Xs）」，不再刷新阶段。 */
export function degradeTaskPolling(pending: PendingSend, misses: number): PendingSend {
  if (misses < TASK_NOT_FOUND_LIMIT) return { ...pending, taskMisses: misses }
  return { ...pending, taskMisses: misses, stage: null }
}

export function isDegraded(pending: PendingSend): boolean {
  return pending.taskMisses >= TASK_NOT_FOUND_LIMIT
}

/**
 * 任务状态 → 本轮分支：只有终态才停止轮询。
 * succeeded=换服务端消息；waiting_user=补问；failed/retryable=错误态可重试。
 */
export type TaskOutcome = 'polling' | 'succeeded' | 'waiting_user' | 'failed'

export function taskOutcome(state: string): TaskOutcome {
  if (state === 'succeeded') return 'succeeded'
  if (state === 'waiting_user') return 'waiting_user'
  if (state === 'failed' || state === 'retryable') return 'failed'
  return 'polling'
}

/** 202 受理回执带回 task_id：从第一秒就按真实任务阶段轮询。 */
export function attachTaskId(
  pending: PendingSend,
  taskId: string | null | undefined,
): PendingSend {
  if (!taskId || pending.taskId === taskId) return pending
  return { ...pending, taskId, taskMisses: 0 }
}

export function failPendingSend(pending: PendingSend, failure: SendFailure): PendingSend {
  return { ...pending, status: 'failed', failure, settled: false }
}

export function settlePendingSend(pending: PendingSend, reply: string | null): PendingSend {
  return { ...pending, status: 'running', settled: true, reply, failure: null }
}

export function pendingBubble(pending: PendingSend, now: number): PendingBubble {
  const stageLabel = pending.stage ? taskStateLabels[pending.stage] : null
  return {
    status: pending.status,
    stageLabel,
    elapsedSeconds: elapsedSeconds(pending, now),
    hint: SEND_HINT,
    errorMessage: pending.failure?.message ?? null,
    canRetry: pending.status === 'failed',
    degraded: isDegraded(pending),
  }
}

/**
 * 本轮气泡只在它所属的会话里显示。
 *
 * 新对话在首个 202 回执后就有稳定会话 id（`createdId`），页面用它作为当前会话；
 * 因此这里统一按“当前会话 id = 路由参数 ?? 已创建 id”判断，避免新对话期间
 * 把正在运行的气泡隐藏掉（隐藏会让发送按钮提前解禁，下一条消息被当成新会话）。
 */
export function visiblePending(
  pending: PendingSend | null,
  conversationId: string | undefined,
  createdId: string | null,
): PendingSend | null {
  if (!pending) return null
  const activeId = conversationId ?? createdId ?? undefined
  if (!activeId) return pending
  if (!pending.conversationId) return null
  return pending.conversationId === activeId ? pending : null
}

function iso(instant: number): string {
  return new Date(instant).toISOString()
}

function sameLast(base: ThreadMessage[], role: ChatMessage['role'], content: string): boolean {
  const last = base.at(-1)
  return Boolean(last && last.role === role && last.content === content)
}

function contains(base: ThreadMessage[], role: ChatMessage['role'], content: string): boolean {
  return base.some((message) => message.role === role && message.content === content)
}

/**
 * 线程消息 = 会话里的服务端消息 + 本轮的乐观用户消息与占位气泡。
 * 服务端一旦带回同一轮消息（回执或 refetch），乐观消息让位，不会出现重复。
 */
export function buildThreadMessages(
  conversation: Conversation | null,
  pending: PendingSend | null,
  now: number,
): ThreadMessage[] {
  const base: ThreadMessage[] = conversation ? [...conversation.messages] : []
  if (!pending) return base
  const createdAt = iso(pending.startedAt)
  // 已结算时按「内容已存在」判断：服务端可能把本轮两条消息排在更靠后。
  const userEchoed = pending.settled
    ? contains(base, 'user', pending.text)
    : sameLast(base, 'user', pending.text)
  if (!userEchoed) {
    base.push({
      id: pending.userMessageId,
      role: 'user',
      content: pending.text,
      createdAt,
    })
  }
  if (pending.settled) {
    if (pending.reply && !contains(base, 'assistant', pending.reply)) {
      base.push({
        id: pending.replyMessageId,
        role: 'assistant',
        content: pending.reply,
        createdAt,
      })
    }
    return base
  }
  base.push({
    id: pending.replyMessageId,
    role: 'assistant',
    content: '',
    createdAt,
    pending: pendingBubble(pending, now),
  })
  return base
}
