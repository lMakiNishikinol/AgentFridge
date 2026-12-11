import axios from 'axios'
import { z } from 'zod'
import {
  ApiResponseError,
  apiFailure,
  publicErrorMessage,
} from '../../../shared/api/apiResponse.ts'

// W08 本轮回执。异步受理后 POST 立即返回 202：state=queued + task_id，
// 消息与提案等任务终态后再读会话。``error`` 按可缺省处理。
export const messageSendSchema = z.object({
  request_id: z.string().min(1),
  state: z.enum(['queued', 'succeeded', 'needs_input', 'failed']),
  reply: z.string().nullable().optional(),
  missing_fields: z.array(z.string()).optional(),
  proposal: z.record(z.string(), z.unknown()).nullable().optional(),
  task_id: z.string().nullable().optional(),
  thread_id: z.string().optional(),
  input_version: z.number().int().optional(),
  error: z
    .object({
      code: z.string().min(1),
      message: z.string().optional(),
      details: z.unknown().optional(),
    })
    .nullable()
    .optional(),
})
export type MessageSendData = z.infer<typeof messageSendSchema>

export const SEND_FAILED_FALLBACK = '云端处理失败，请点重试。'
export const SEND_TIMEOUT_MESSAGE = '云端响应超时，请稍后点重试。'

/** 云端终态失败时的气泡文案：优先用后端 error.code 的中文映射。 */
export function sendFailureMessage(
  send: Pick<MessageSendData, 'state' | 'error'>,
): string | null {
  if (send.state !== 'failed') return null
  const code = send.error?.code
  return code ? publicErrorMessage(code) : SEND_FAILED_FALLBACK
}

/** POST 本身抛错（网络、超时、信封错误）时的气泡文案。 */
export function sendErrorMessage(error: unknown): string {
  const failure = apiFailure(error)
  if (failure) return publicErrorMessage(failure.code)
  if (error instanceof ApiResponseError) return publicErrorMessage(error.code)
  if (axios.isAxiosError(error) && error.code === 'ECONNABORTED') return SEND_TIMEOUT_MESSAGE
  return SEND_FAILED_FALLBACK
}

/** 用回执的 reply/missing_fields 生成要显示的助手文本；都没有时返回 null。 */
export function sendReplyText(
  send: Pick<MessageSendData, 'state' | 'reply' | 'missing_fields'>,
): string | null {
  const reply = send.reply?.trim()
  if (reply) return reply
  if (send.state === 'needs_input' && send.missing_fields?.length) {
    return `还需要补充：${send.missing_fields.join('、')}`
  }
  return null
}

/** 任务终态里的回复文本：优先 reply，其次把补问字段列成一句。 */
export function taskReplyText(
  result: { reply?: string | null; missing_fields?: string[] } | null | undefined,
): string | null {
  const reply = result?.reply?.trim()
  if (reply) return reply
  if (result?.missing_fields?.length) {
    return `还需要补充：${result.missing_fields.join('、')}`
  }
  return null
}

export const TASK_RETRYABLE_MESSAGE = '云端处理异常，请点重试。'

/** 任务 state=failed|retryable 时的气泡文案：有 error.code 就用中文映射。 */
export function taskFailureMessage(
  state: string,
  error?: { code?: string } | null,
): string | null {
  if (state !== 'failed' && state !== 'retryable') return null
  const code = error?.code
  if (code) return publicErrorMessage(code)
  return state === 'retryable' ? TASK_RETRYABLE_MESSAGE : SEND_FAILED_FALLBACK
}
