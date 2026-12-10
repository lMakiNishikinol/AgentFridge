import { z } from 'zod'
import { displayTime } from '../../../shared/utils/businessTime.ts'
import type { ModelSettingsData, ModelSettingsInput } from '../api/modelSettingsProtocol.ts'

/** 向量模型改动的后果必须说清楚，绝不暗示"改完立即生效"。 */
export const EMBEDDING_REBUILD_WARNING =
  '更换向量模型会导致已有向量索引失效，需要重建索引。保存只改配置，不会立即生效，也不会自动重建索引。'

export type ModelFieldKey = keyof ModelSettingsInput

export interface ModelFieldMeta {
  key: ModelFieldKey
  label: string
  purpose: string
  /** 只有需要额外后果提示的字段才带 warning。 */
  warning: string | null
}

export const MODEL_FIELDS: readonly ModelFieldMeta[] = [
  {
    key: 'vision_model',
    label: '识图模型',
    purpose: '用于识别照片里的食材图像。',
    warning: null,
  },
  {
    key: 'chat_model',
    label: '聊天模型',
    purpose: '用于对话、菜谱与饮食建议的文本生成。',
    warning: null,
  },
  {
    key: 'embedding_model',
    label: '向量模型',
    purpose: '用于菜谱知识库的向量化与检索。',
    warning: EMBEDDING_REBUILD_WARNING,
  },
]

export function isModelFieldKey(value: unknown): value is ModelFieldKey {
  return MODEL_FIELDS.some((field) => field.key === value)
}

const modelName = (label: string) =>
  z.string().trim().min(1, `请填写${label}名称`).max(200, `${label}名称过长`)

// 三个字段都必须有值：清空不等于"恢复默认"，恢复默认走 reset 接口。
export const modelSettingsFormSchema = z.object({
  vision_model: modelName('识图模型'),
  chat_model: modelName('聊天模型'),
  embedding_model: modelName('向量模型'),
})

export type ModelFieldErrors = Partial<Record<keyof ModelSettingsInput, string>>

/** 逐字段错误，供输入框下方就地展示；全部合法时返回空对象。 */
export function formFieldErrors(form: ModelSettingsInput): ModelFieldErrors {
  const parsed = modelSettingsFormSchema.safeParse(form)
  if (parsed.success) return {}
  const errors: ModelFieldErrors = {}
  for (const issue of parsed.error.issues) {
    const key = issue.path[0]
    if (isModelFieldKey(key) && !errors[key]) errors[key] = issue.message
  }
  return errors
}

export function toFormValues(values: ModelSettingsInput): ModelSettingsInput {
  return {
    vision_model: values.vision_model,
    chat_model: values.chat_model,
    embedding_model: values.embedding_model,
  }
}

/** 每个字段下方固定展示的默认值行。 */
export function defaultText(value: string): string {
  const trimmed = value.trim()
  return `默认值：${trimmed ? trimmed : '后端未配置'}`
}

/** 有效值与默认值不同即为该字段已自定义。 */
export function isFieldOverridden(
  values: ModelSettingsInput,
  defaults: ModelSettingsInput,
  key: keyof ModelSettingsInput,
): boolean {
  return values[key].trim() !== defaults[key].trim()
}

/** 表单与后端有效值是否有差异；相等时禁止提交。 */
export function isFormDirty(form: ModelSettingsInput, saved: ModelSettingsInput): boolean {
  return MODEL_FIELDS.some((field) => form[field.key].trim() !== saved[field.key].trim())
}

export interface ModelFieldView extends ModelFieldMeta {
  id: string
  value: string
  defaultText: string
  overridden: boolean
}

export interface ModelSettingsView {
  fields: ModelFieldView[]
  overridden: boolean
  statusText: string
  updatedText: string
}

/**
 * 初始输入值必须来自后端 effective（而不是 defaults），
 * 默认值只作为说明行展示。
 */
export function modelSettingsView(data: ModelSettingsData): ModelSettingsView {
  return {
    overridden: data.overridden,
    statusText: data.overridden ? '已自定义' : '使用后端默认值',
    updatedText: data.overridden
      ? `最近更新：${data.updated_at ? displayTime(data.updated_at) : '未记录'}`
      : '尚未自定义',
    fields: MODEL_FIELDS.map((meta) => ({
      ...meta,
      id: `model-${meta.key}`,
      value: data.effective[meta.key],
      defaultText: defaultText(data.defaults[meta.key]),
      overridden: isFieldOverridden(data.effective, data.defaults, meta.key),
    })),
  }
}

/** 后端有效值或时间戳变化时改变这个 key，让表单以新的 effective 重建。 */
export function formSyncKey(data: ModelSettingsData): string {
  const { vision_model, chat_model, embedding_model } = data.effective
  return [
    data.updated_at ?? 'never',
    String(data.overridden),
    vision_model,
    chat_model,
    embedding_model,
  ].join('|')
}

/** 恢复默认的二次确认状态机：未打开或正在提交时一律不允许再次发起。 */
export interface ResetConfirmState {
  open: boolean
  pending: boolean
}

export const closedResetConfirm: ResetConfirmState = { open: false, pending: false }

export function openResetConfirm(): ResetConfirmState {
  return { open: true, pending: false }
}

export function closeResetConfirm(): ResetConfirmState {
  return closedResetConfirm
}

export function beginResetConfirm(state: ResetConfirmState): ResetConfirmState | null {
  if (!state.open || state.pending) return null
  return { open: true, pending: true }
}

export function settleResetConfirm(
  _state: ResetConfirmState,
  succeeded: boolean,
): ResetConfirmState {
  return succeeded ? closedResetConfirm : { open: true, pending: false }
}
