import { z } from 'zod'
import { readApiData } from '@/shared/api/apiResponse'
import { http } from '@/shared/api/http'
import { newOperationKey } from '@/shared/api/operationKey'
import {
  createExperimentPayload,
  experimentListParams,
  ratingPayload,
  readExperimentDetail,
  readExperimentPage,
  readExperimentPromotion,
  trialPayload,
} from '@/features/experiments/api/experimentsProtocol'
import type {
  CreateExperimentInput,
  ExperimentDetail,
  ExperimentListQuery,
  ExperimentPage,
  ExperimentPromotionResult,
  RatingInput,
  TrialInput,
} from '@/features/experiments/types/experiments'

// 写操作沿用既有约定：一次用户动作一个稳定 Key，重试同一动作复用同一个 Key。
function writeHeaders() {
  return { 'Idempotency-Key': newOperationKey() }
}

// 写回执字段未在契约中固定，这里只校验信封成功，不猜响应体。
function acceptWrite(body: unknown) {
  readApiData(body, z.unknown())
}

export async function listExperiments(
  query: ExperimentListQuery = {},
  signal?: AbortSignal,
): Promise<ExperimentPage> {
  const response = await http.get<unknown>('/experiments', {
    params: experimentListParams(query),
    signal,
  })
  return readExperimentPage(response.data)
}

export async function getExperiment(
  experimentRef: string,
  signal?: AbortSignal,
): Promise<ExperimentDetail> {
  const response = await http.get<unknown>(
    `/experiments/${encodeURIComponent(experimentRef)}`,
    { signal },
  )
  return readExperimentDetail(response.data)
}

export async function createExperiment(
  input: CreateExperimentInput,
): Promise<void> {
  const response = await http.post<unknown>(
    '/experiments',
    createExperimentPayload(input),
    { headers: writeHeaders() },
  )
  acceptWrite(response.data)
}

export async function recordExperimentTrial(
  experimentRef: string,
  input: TrialInput,
): Promise<void> {
  const response = await http.post<unknown>(
    `/experiments/${encodeURIComponent(experimentRef)}/trials`,
    trialPayload(input),
    { headers: writeHeaders() },
  )
  acceptWrite(response.data)
}

export async function recordExperimentRating(
  experimentRef: string,
  input: RatingInput,
): Promise<void> {
  const response = await http.post<unknown>(
    `/experiments/${encodeURIComponent(experimentRef)}/ratings`,
    ratingPayload(input),
    { headers: writeHeaders() },
  )
  acceptWrite(response.data)
}

export async function promoteExperiment(
  experimentRef: string,
): Promise<ExperimentPromotionResult> {
  const response = await http.post<unknown>(
    `/experiments/${encodeURIComponent(experimentRef)}/promote`,
    {},
    { headers: writeHeaders() },
  )
  // 回执是 ExperimentDetail + already_promoted：重复调用不写库，只置标记。
  return readExperimentPromotion(response.data)
}
