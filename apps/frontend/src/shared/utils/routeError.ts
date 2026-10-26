import { isRouteErrorResponse } from 'react-router'

export function isAppRouteError(error: unknown): error is AppRouteError {
  if (typeof error !== 'object' || error === null) return false

  return (
    'kind' in error && error.kind === 'appRouteError' &&
    'status' in error && typeof error.status === 'number' &&
    Number.isInteger(error.status) && error.status >= 400 && error.status <= 599 &&
    'title' in error && typeof error.title === 'string' && error.title.trim().length > 0 &&
    'message' in error && typeof error.message === 'string' && error.message.trim().length > 0 &&
    'retryable' in error && typeof error.retryable === 'boolean' &&
    (!('requestId' in error) || error.requestId === undefined || typeof error.requestId === 'string')
  )
}

export function getRouteErrorDetails(error: unknown): AppRouteError {
  if (isAppRouteError(error)) return error

  if (isRouteErrorResponse(error)) {
    const status = Number.isInteger(error.status) && error.status >= 400 && error.status <= 599
      ? error.status
      : 500

    if (status === 404) {
      return {
        kind: 'appRouteError', status, retryable: false,
        title: '没有找到这个页面',
        message: '链接可能已变更，或地址输入有误。请检查地址，或返回首页继续浏览。',
      }
    }

    if (status === 401 || status === 403) {
      return {
        kind: 'appRouteError', status, retryable: false,
        title: '暂时无法访问此页面',
        message: '当前会话无法访问此内容，请确认登录状态和访问权限，或返回首页。',
      }
    }

    if (status === 429) {
      return {
        kind: 'appRouteError', status, retryable: true,
        title: '请求有些频繁',
        message: '请稍候片刻再重试，或返回首页继续浏览。',
      }
    }

    return {
      kind: 'appRouteError', status, retryable: status >= 500 || status === 408,
      title: '暂时无法打开此页面',
      message: '页面请求暂时无法完成。请稍后重试，或返回首页。',
    }
  }

  // Native Error messages and arbitrary thrown values may contain private details.
  return {
    kind: 'appRouteError', status: 500, retryable: true,
    title: '页面暂时无法加载',
    message: '加载页面时遇到了问题。你可以重新尝试，或返回首页继续使用。',
  }
}
