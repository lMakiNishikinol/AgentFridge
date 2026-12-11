const DEFAULT_API_BASE = '/api/v1'

function envApiBase(): string | undefined {
  const env = (import.meta as unknown as {
    env?: Record<string, string | undefined>
  }).env
  return env?.VITE_API_BASE_URL
}

/** 与 shared/api/http.ts 保持同一推导：显式配置优先，否则同源 /api/v1。 */
export function apiBaseUrl(configured?: string): string {
  const value = configured ?? envApiBase()
  return value && value.trim() ? value.trim() : DEFAULT_API_BASE
}

/** 去掉末尾的 /api/v1，得到服务根（绝对地址时是 origin，未配置时为空串）。 */
export function apiOrigin(baseUrl: string): string {
  return baseUrl.replace(/\/+$/, '').replace(/\/api\/v1$/, '')
}

/**
 * 后端返回的图片是 /api/... 相对路径：按 API 服务根补全；
 * 绝对 URL、协议相对地址与 data:/blob: 原样返回。
 */
export function resolveImageSrc(
  src: string | null,
  baseUrl: string = apiBaseUrl(),
): string | null {
  if (!src) return src
  const value = src.trim()
  if (!value) return value
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(value)) return value
  if (value.startsWith('//')) return value
  if (!value.startsWith('/api/')) return value
  const origin = apiOrigin(baseUrl)
  return origin ? `${origin}${value}` : value
}
