export {}

declare global {
  /** Frontend route display error; this does not redefine the backend error envelope. */
  interface AppRouteError {
    readonly kind: 'appRouteError'
    readonly status: number
    readonly title: string
    readonly message: string
    readonly retryable: boolean
    readonly requestId?: string
  }
}
