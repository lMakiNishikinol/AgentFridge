import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'
import { taskStates } from '../../../shared/api/taskStates.ts'

const resultSchema = z.object({
  reply: z.string(),
  domain: z.string(),
  stage: z.string(),
  result_ref: z.string().nullable(),
  review_status: z.enum(['not_required', 'passed', 'blocked', 'need_input', 'failed']),
  missing_fields: z.array(z.string()),
})
const taskSchema = z.object({
  request_id: z.string().min(1),
  kind: z.string().min(1),
  state: z.enum(taskStates),
  result: resultSchema.nullable(),
  error: z
    .object({ code: z.string(), message: z.string(), details: z.unknown().optional() })
    .nullable(),
  attempt: z.number().int().nonnegative(),
  updated_at: z.iso.datetime({ offset: true }),
})

export function readTaskResponse(body: unknown) {
  const data = readApiData(body, taskSchema)
  const { request_id: queryRequestId } = z.object({ request_id: z.string() }).parse(body)
  return { data, queryRequestId }
}
export type TaskSnapshot = ReturnType<typeof readTaskResponse>

export const taskStateLabels: Record<TaskSnapshot['data']['state'], string> = {
  queued: '正在排队',
  running: '正在处理',
  waiting_user: '等待补充信息',
  retryable: '等待服务端恢复',
  succeeded: '任务已完成',
  failed: '任务未能完成',
}
