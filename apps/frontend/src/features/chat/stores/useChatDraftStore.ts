import { createAppStore } from '@/shared/store/createAppStore'

interface ChatDraftState {
  revision: number
  reset: () => void
}

export const useChatDraftStore = createAppStore<ChatDraftState>('chatDraft', (set) => ({
  revision: 0,
  reset: () =>
    set((state) => {
      state.revision += 1
    }),
}))
