import { http } from '@/shared/api/http'
import { PendingContractError } from '@/shared/api/apiResponse'
import { readInventory } from '@/features/fridge/api/inventoryProtocol'
import type { FridgeGateway } from '@/features/fridge/types/fridge'

export const backendFridgeGateway: FridgeGateway = {
  list: async (cursor, signal) => {
    const response = await http.get<unknown>('/inventory', {
      params: { cursor: cursor ?? undefined, limit: 20 },
      signal,
    })
    return readInventory(response.data)
  },
  update: async () => {
    throw new PendingContractError()
  },
}
