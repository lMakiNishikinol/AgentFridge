import { PendingContractError } from '@/shared/api/apiResponse'
import type { RecipesGateway } from '@/features/recipes/types/recipes'

// W10 reads a known proposal; no historical recipe or intake endpoints have been agreed yet.
// Replace these adapter methods after the W-side contract is defined, using shared Axios only.
export const backendRecipesGateway: RecipesGateway = {
  read: async () => {
    throw new PendingContractError()
  },
  recordIntake: async () => {
    throw new PendingContractError()
  },
}
