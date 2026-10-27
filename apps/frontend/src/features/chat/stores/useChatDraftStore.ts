import { createAppStore } from '@/shared/store/createAppStore'
import { defaultAgentSlug } from '@/features/chat/config/agents'

interface ChatDraftState {
  agent: string
  revision: number
  reset: (agent?: string) => void
}

export const useChatDraftStore = createAppStore<ChatDraftState>('chatDraft', (set) => ({
  agent: defaultAgentSlug,
  revision: 0,
  reset: (agent = defaultAgentSlug) =>
    set((state) => {
      state.agent = agent
      state.revision += 1
    }),
}))
