import axios from 'axios'
import { z } from 'zod'
import {
  publicErrorMessage,
  requestErrorMessage,
} from '../../../shared/api/apiResponse.ts'

// 冻结契约（GET/PUT/POST /api/v1/settings/models）以 effective 为唯一权威值：
// 后端已经算好"覆盖值或默认值"，前端不再自行回退，避免两边各说一套。
const modelValuesSchema = z.object({
  vision_model: z.string(),
  chat_model: z.string(),
  embedding_model: z.string(),
})

export const modelSettingsSchema = z.object({
  connections: z
    .record(
      z.string(),
      z.object({ base_url: z.string(), key_configured: z.boolean() }),
    )
    .default({}),
  effective: modelValuesSchema,
  defaults: modelValuesSchema,
  overridden: z.boolean(),
  // 从未自定义过后端可能省略或返回 null；这里统一归一成 null。
  updated_at: z.string().nullable().optional(),
})

export type ModelSettingsValues = z.infer<typeof modelValuesSchema>
export type ModelSettingsData = Omit<
  z.infer<typeof modelSettingsSchema>,
  'updated_at'
> & {
  updated_at: string | null
}
export type ModelSettingsInput = ModelSettingsValues

// 契约示例的响应体只画了 ok + data；request_id 等附加字段不参与判定，
// 未知字段被 zod 剔除，因此带不带 request_id 都能读。
const successEnvelopeSchema = z.object({
  ok: z.literal(true),
  data: modelSettingsSchema,
})
const failureEnvelopeSchema = z.object({
  ok: z.literal(false),
  request_id: z.string().optional(),
  error: z.object({ code: z.string().min(1), message: z.string() }),
})

/** ok:false 但仍以 2xx 返回时的错误，保留后端文案以便原样展示。 */
export class ModelSettingsError extends Error {
  readonly code: string
  readonly requestId: string | null
  readonly backendMessage: string | null

  constructor(
    code: string,
    requestId: string | null,
    backendMessage: string | null,
  ) {
    super(`MODEL_SETTINGS_FAILED: ${code}`)
    this.name = 'ModelSettingsError'
    this.code = code
    this.requestId = requestId
    this.backendMessage = backendMessage
  }
}

function failureOf(
  body: unknown,
): { code: string; requestId: string | null; message: string } | null {
  const parsed = failureEnvelopeSchema.safeParse(body)
  if (!parsed.success) return null
  return {
    code: parsed.data.error.code,
    requestId: parsed.data.request_id ?? null,
    message: parsed.data.error.message,
  }
}

export function readModelSettings(body: unknown): ModelSettingsData {
  const success = successEnvelopeSchema.safeParse(body)
  if (!success.success) {
    // 先区分"后端明确拒绝"和"契约形状不符"，前者要展示后端文案，后者不能猜。
    const failure = failureOf(body)
    if (failure)
      throw new ModelSettingsError(
        failure.code,
        failure.requestId,
        failure.message,
      )
    throw new Error('MODEL_SETTINGS_CONTRACT_MISMATCH')
  }
  return {
    ...success.data.data,
    updated_at: success.data.data.updated_at ?? null,
  }
}

/**
 * 写入类接口只要求"成功即可"：响应体可选，读不出完整设置时返回 null，
 * 由调用方重新 GET 一次，而不是把写操作的成功误判成失败。
 */
export function readOptionalModelSettings(
  body: unknown,
): ModelSettingsData | null {
  try {
    return readModelSettings(body)
  } catch (error) {
    if (error instanceof ModelSettingsError) throw error
    return null
  }
}

/** 只提交契约里的三个字段，并去掉用户输入的首尾空白。 */
export function modelSettingsPayload(
  input: ModelSettingsInput,
): ModelSettingsInput {
  return {
    vision_model: input.vision_model.trim(),
    chat_model: input.chat_model.trim(),
    embedding_model: input.embedding_model.trim(),
  }
}

/**
 * 失败文案优先使用后端 error.message（任务要求不吞错），
 * 取不到时才回落到项目统一的错误映射。
 */
export function modelSettingsErrorMessage(error: unknown): string {
  if (error instanceof ModelSettingsError) {
    const message = error.backendMessage?.trim()
    return message ? message : publicErrorMessage(error.code)
  }
  if (axios.isAxiosError(error)) {
    const failure = failureOf(error.response?.data)
    const message = failure?.message.trim()
    if (message) return message
  }
  return requestErrorMessage(error)
}

export type ModelPurpose = 'vision' | 'chat' | 'embedding'
export interface ConnectionSettingsInput extends Partial<ModelSettingsInput> {
  connections?: Partial<
    Record<
      ModelPurpose,
      { base_url?: string; api_key?: string; clear_key?: boolean }
    >
  >
}
