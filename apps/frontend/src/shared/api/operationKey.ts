/**
 * Stable, opaque operation key for one user action. A retried submit keeps the
 * same key; a new user action gets a new one, so the server can replay safely.
 */
export function newOperationKey(): string {
  const webCrypto = globalThis.crypto
  if (typeof webCrypto?.randomUUID === 'function') return webCrypto.randomUUID()
  const random = new Uint8Array(16)
  webCrypto?.getRandomValues?.(random)
  return [...random].map((value) => value.toString(16).padStart(2, '0')).join('')
}
