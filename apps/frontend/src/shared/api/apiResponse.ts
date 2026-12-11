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
  OPTION_NOT_CONFIRMABLE: '所选方案目前不可确认，请刷新提案查看原因。',
  PROPOSAL_CONFLICT: '提案或业务资料已变化，请刷新并核对。',
  MODEL_NOT_CONFIGURED: '请在模型设置中填写 API 地址和模型名称。',
  MODEL_SETTINGS_UNAVAILABLE: '无法读取模型设置，请检查后端连接。',
  MODEL_CONNECTION_FAILED: '模型连接失败，请检查 API 地址、Key 和模型名称。',
  UPSTREAM_UNAUTHORIZED: '云端服务认证失败，请检查后端凭据。',
  UPSTREAM_FORBIDDEN: '云端服务拒绝访问，请检查后端权限。',
  UPSTREAM_RESPONSE_INVALID: '云端服务响应格式不匹配。',
  UNAUTHENTICATED: '登录状态已失效，请重新登录。',
  FORBIDDEN: '本次请求未获授权，请检查会话或权限后重试。',
  VALIDATION_ERROR: '请检查填写内容后重新提交。',
  VERSION_CONFLICT: '内容已发生变化，请刷新后重新审阅。',
  IDEMPOTENCY_CONFLICT: '这次操作的内容与先前提交不一致，请核对后重试。',
  NOT_FOUND: '暂时没有找到这项服务或记录。',
  INVALID_STATE: '当前记录状态不允许这一步操作，请刷新后核对。',
  INSUFFICIENT_STOCK: '可用库存不足，请核对数量后再试。',
  REVIEW_REQUIRED: '这一步仍需独立复核，暂时不能确认。',
  PROPOSAL_EXPIRED: '这项提案已过期，请重新生成后再确认。',
  PROPOSAL_REVIEW_BLOCKED: '该提案未通过独立复核，不能确认。',
  INGREDIENT_EXPIRED: '相关食材已过期，请刷新提案。',
  EXECUTION_CONFLICT: '该回合已被消费或过期，请重新读取会话。',
  EXPERIMENT_NOT_TASTY: '这次实验没有被评为“好吃”，暂时不能转为历史菜谱。',
  EXPERIMENT_NOT_TRIED: '这次实验还没有试做记录，请先记录一次试做。',
  EXPERIMENT_SOURCE_INVALID: '只有已通过复核的用餐提案才能建立实验配方。',
  CONTEXT_EXPIRED: '会话上下文已失效，请重新开始这一步。',
  UPSTREAM_UNAVAILABLE: '助手服务暂时不可用，请稍后重试。',
  UPSTREAM_PROTOCOL_ERROR: '助手返回的内容暂时无法处理，请稍后重试。',
  UPSTREAM_TIMEOUT: '助手处理超时，请稍后查看任务状态。',
  RATE_LIMITED: '操作有些频繁，请稍后再试。',
  INTERNAL_ERROR: '服务暂时无法处理这一步，请稍后重试。',
  CONTRACT_NOT_ENABLED: '服务尚未启动，请检查后端运行配置。',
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

/** A missing record is a business state (e.g. deleted recipe), not a transport fault. */
export function isNotFoundError(error: unknown): boolean {
  if (apiFailure(error)?.code === 'NOT_FOUND') return true
  return axios.isAxiosError(error) && error.response?.status === 404
}

export function readApiData<T>(body: unknown, schema: z.ZodType<T>): T {
  const envelope = envelopeSchema.parse(body)
  if (!envelope.ok)
    throw new ApiResponseError(
      envelope.error.code,
      envelope.request_id,
      envelope.error.details,
    )
  return schema.parse(envelope.data)
}

export function requestErrorMessage(error: unknown): string {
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
      case 502:
      case 503:
      case 504:
        return '家庭服务暂时不可用，请稍后重试。'
      default:
        return '暂时无法连接家庭服务，请稍后重试。'
    }
  }
  return '暂时无法读取内容，请稍后重试。'
}
