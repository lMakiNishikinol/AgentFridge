import { AxiosHeaders, isAxiosError, type AxiosInstance } from 'axios'

interface SessionHttpOptions {
  getCsrfToken: () => string | null
  onUnauthorized: () => void
}

function isSessionEntry(url: string | undefined): boolean {
  return /(?:^|\/)session\/?$/.test((url ?? '').split('?')[0] ?? '')
}

export function installSessionHttp(client: AxiosInstance, options: SessionHttpOptions): () => void {
  const request = client.interceptors.request.use((config) => {
    const method = config.method?.toLowerCase() ?? 'get'
    const token = options.getCsrfToken()
    if (
      ['post', 'put', 'patch', 'delete'].includes(method) &&
      !isSessionEntry(config.url) &&
      token
    ) {
      config.headers = AxiosHeaders.from(config.headers)
      // Explicit caller headers are preserved. Invalid values are not silently rewritten.
      if (!config.headers.has('X-CSRF-Token')) config.headers.set('X-CSRF-Token', token)
    }
    return config
  })
  const response = client.interceptors.response.use(undefined, (error: unknown) => {
    if (
      isAxiosError(error) &&
      error.response?.status === 401 &&
      !isSessionEntry(error.config?.url)
    ) {
      options.onUnauthorized()
    }
    // A 403 can be a CSRF/scope rejection while the session is still valid.
    return Promise.reject(error)
  })
  return () => {
    client.interceptors.request.eject(request)
    client.interceptors.response.eject(response)
  }
}
