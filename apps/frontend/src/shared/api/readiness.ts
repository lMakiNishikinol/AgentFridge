import { z } from 'zod'
import { apiFailure, readApiData } from './apiResponse.ts'

/**
 * `/readyz` is an operations probe at the API root. It is not part of the
 * `/api/v1` business contract and never blocks business requests.
 */
export type ReadinessStatus = 'ready' | 'not-ready' | 'offline'

export interface ReadinessState {
  status: ReadinessStatus
  /** Error code reported by `GET /readyz`, or `HTTP_<status>` / `NETWORK_ERROR`. */
  code: string | null
  /** ISO instant of the last probe; null before the first completed probe. */
  checkedAt: string | null
}

export interface ReadyzResult {
  /** HTTP status; null means no response arrived (offline, DNS, timeout). */
  status: number | null
  body?: unknown
  checkedAt: string
}

const readySchema = z.object({ status: z.literal('ready'), database: z.literal('ok') })

/** `/api/v1` is the business prefix; the probe lives one level above it. */
export function readyzPath(baseUrl: string): string {
  const trimmed = baseUrl.replace(/\/+$/, '')
  const root = trimmed.endsWith('/api/v1')
    ? trimmed.slice(0, -'/api/v1'.length)
    : trimmed
  return `${root}/readyz`
}

/**
 * A probe without an HTTP response is offline; any answered failure (including
 * 503 while the database is not migrated) is "not ready" rather than "offline".
 */
export function readinessFromResult(result: ReadyzResult): ReadinessState {
  if (result.status === null)
    return { status: 'offline', code: 'NETWORK_ERROR', checkedAt: result.checkedAt }
  if (result.status < 200 || result.status >= 300)
    return {
      status: 'not-ready',
      code: failureCode(result.body) ?? `HTTP_${result.status}`,
      checkedAt: result.checkedAt,
    }
  try {
    readApiData(result.body, readySchema)
    return { status: 'ready', code: null, checkedAt: result.checkedAt }
  } catch (error) {
    return {
      status: 'not-ready',
      code: apiFailure(error)?.code ?? 'NOT_READY',
      checkedAt: result.checkedAt,
    }
  }
}

/** Full wording for tooltips and screen readers. */
export function readinessLabel(state: Pick<ReadinessState, 'status'>): string {
  switch (state.status) {
    case 'ready':
      return '就绪'
    case 'not-ready':
      return '未就绪（数据库未升级或不可用）'
    case 'offline':
      return '离线'
  }
}

/** The navigation column is narrow; the full wording stays in the tooltip. */
export function readinessShortLabel(state: Pick<ReadinessState, 'status'>): string {
  switch (state.status) {
    case 'ready':
      return '就绪'
    case 'not-ready':
      return '未就绪'
    case 'offline':
      return '离线'
  }
}

// The probe failure envelope is only inspected when it is shaped like one;
// proxies and load balancers may answer with HTML, which yields no business code.
function failureCode(body: unknown): string | null {
  try {
    readApiData(body, z.unknown())
    return null
  } catch (error) {
    return apiFailure(error)?.code ?? null
  }
}
