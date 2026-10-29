import { createAppStore } from '@/shared/store/createAppStore'
import { getPreviewGeneration } from '@/shared/utils/previewStorage'

interface HealthPreviewState {
  scenario: 'default' | 'personalized'
  generation: number
  setScenario: (scenario: HealthPreviewState['scenario']) => void
}
export const useHealthPreviewStore = createAppStore<HealthPreviewState>('healthPreview', (set) => ({
  scenario: 'default',
  generation: getPreviewGeneration(),
  setScenario: (scenario) =>
    set((state) => {
      state.scenario = scenario
      state.generation = getPreviewGeneration()
    }),
}))
