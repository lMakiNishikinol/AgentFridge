import { createAppStore } from '@/shared/store/createAppStore'
import {
  previewSessionKey,
  readSessionValue,
  writeSessionValue,
} from '@/shared/utils/previewStorage'

export const previewEnabled =
  import.meta.env.DEV && import.meta.env.VITE_FRONTEND_PREVIEW !== 'false'

interface PreviewState {
  active: boolean
  setActive: (active: boolean) => void
}

export const usePreviewSessionStore = createAppStore<PreviewState>('previewSession', (set) => ({
  active: previewEnabled && readSessionValue(previewSessionKey) === 'active',
  setActive: (active) => {
    writeSessionValue(previewSessionKey, active ? 'active' : '')
    set((state) => {
      state.active = previewEnabled && active
    })
  },
}))
