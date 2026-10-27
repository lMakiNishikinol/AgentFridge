import axios from 'axios'
import { z } from 'zod'

const failureSchema = z.object({
  code: z.string().min(1),
  message: z.string(),
  details: z.unknown().optional(),
})
const envelopeSchema = z
  .discriminatedUnion('ok', [
    z.object({
      ok: z.literal(true),
      request_id: z.string().min(1),
      data: z.unknown(),
      error: z.null(),
    }),
    z.object({
      ok: z.literal(false),
      request_id: z.string().min(1),
      data: z.null(),
      error: failureSchema,
    }),
  ])
  .refine((value) => Object.hasOwn(value, 'data'))

export class ApiResponseError extends Error {
  readonly code: string
  readonly requestId: string
  readonly details: unknown
  constructor(code: string, requestId: string, details?: unknown) {
    super('API_RESPONSE_FAILED')
    this.name = 'ApiResponseError'
    this.code = code
    this.requestId = requestId
    this.details = details
  }
}

const publicErrorMessages: Record<string, string> = {
  UNAUTHENTICATED: '登录状态已失效，请重新登录。',
  FORBIDDEN: '本次请求未获授权，请检查会话或权限后重试。',
  VALIDATION_ERROR: '请检查填写内容后重新提交。',
  VERSION_CONFLICT: '内容已发生变化，请刷新后重新审阅。',
  IDEMPOTENCY_CONFLICT: '这次操作的内容与先前提交不一致，请核对后重试。',
  NOT_FOUND: '暂时没有找到这项服务或记录。',
  UPSTREAM_UNAVAILABLE: '助手服务暂时不可用，请稍后重试。',
  UPSTREAM_PROTOCOL_ERROR: '助手返回的内容暂时无法处理，请稍后重试。',
  UPSTREAM_TIMEOUT: '助手处理超时，请稍后查看任务状态。',
  RATE_LIMITED: '操作有些频繁，请稍后再试。',
}

export function apiFailure(
  error: unknown,
): { code: string; requestId: string; details?: unknown } | null {
  if (error instanceof ApiResponseError) return error
  if (!axios.isAxiosError(error)) return null
  const result = envelopeSchema.safeParse(error.response?.data)
  return result.success && !result.data.ok
    ? {
        code: result.data.error.code,
        requestId: result.data.request_id,
        details: result.data.error.details,
      }
    : null
}

export function publicErrorMessage(code: string): string {
  return publicErrorMessages[code] ?? '操作暂时未能完成，请稍后重试。'
}

export class PendingContractError extends Error {
  constructor() {
    super('相关接口尚未接入，请稍后再试。')
    this.name = 'PendingContractError'
  }
}

export function readApiData<T>(body: unknown, schema: z.ZodType<T>): T {
  const envelope = envelopeSchema.parse(body)
  if (!envelope.ok)
    throw new ApiResponseError(envelope.error.code, envelope.request_id, envelope.error.details)
  return schema.parse(envelope.data)
}

export function requestErrorMessage(error: unknown): string {
  if (error instanceof PendingContractError) return error.message
  const failure = apiFailure(error)
  if (failure) return publicErrorMessage(failure.code)
  if (axios.isAxiosError(error)) {
    switch (error.response?.status) {
      case 401:
        return '账号或登录状态无效，请重新登录。'
      case 403:
        return '本次请求未获授权，请检查会话或权限后重试。'
      case 404:
        return '暂时没有找到这项服务或记录。'
      case 409:
        return '内容已发生变化，请刷新后再试。'
      case 422:
        return '请检查填写内容后重新提交。'
      case 429:
        return '操作有些频繁，请稍后再试。'
      default:
        return '暂时无法连接家庭服务，请稍后重试。'
    }
  }
  return '暂时无法读取内容，请稍后重试。'
}
