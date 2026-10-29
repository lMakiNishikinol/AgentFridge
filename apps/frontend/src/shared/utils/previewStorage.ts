export const previewSessionKey = 'agentfridge.preview.session'
export const previewHistoryKey = 'agentfridge.preview.conversations.v1'
let previewGeneration = 0

export function getPreviewGeneration(): number {
  return previewGeneration
}

export function readSessionValue(key: string): string | null {
  try {
    return sessionStorage.getItem(key)
  } catch {
    return null
  }
}

export function writeSessionValue(key: string, value: string): void {
  try {
    sessionStorage.setItem(key, value)
  } catch {
    /* Preview still works in memory when storage is unavailable. */
  }
}

export function clearPreviewWorkspace(): void {
  previewGeneration += 1
  try {
    for (let index = sessionStorage.length - 1; index >= 0; index -= 1) {
      const key = sessionStorage.key(index)
      if (key?.startsWith('agentfridge.preview.')) sessionStorage.removeItem(key)
    }
    // Also supports restricted storage implementations without enumeration.
    sessionStorage.removeItem(previewSessionKey)
    sessionStorage.removeItem(previewHistoryKey)
  } catch {
    /* No browser data to clear when storage is unavailable. */
  }
}
