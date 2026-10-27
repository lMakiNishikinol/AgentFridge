export const previewSessionKey = 'agentfridge.preview.session'
export const previewHistoryKey = 'agentfridge.preview.conversations.v1'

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
  try {
    sessionStorage.removeItem(previewSessionKey)
    sessionStorage.removeItem(previewHistoryKey)
  } catch {
    /* No browser data to clear when storage is unavailable. */
  }
}
