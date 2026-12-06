import { http } from '@/shared/api/http'
import { newOperationKey } from '@/shared/api/operationKey'
import {
  lotCorrectionForm,
  lotCorrectionPayload,
  readInventory,
  readLotCorrection,
} from '@/features/fridge/api/inventoryProtocol'
import type { FridgeGateway } from '@/features/fridge/types/fridge'

export const backendFridgeGateway: FridgeGateway = {
  list: async (cursor, signal, filters) => {
    const response = await http.get<unknown>('/inventory', {
      // Filters apply to the whole authorized inventory, not just loaded pages.
      params: { cursor: cursor ?? undefined, limit: 20, ...filters },
      signal,
    })
    return readInventory(response.data)
  },
  update: async (input) => {
    const payload = lotCorrectionPayload(input)
    const headers = { 'Idempotency-Key': newOperationKey() }
    const path = `/inventory/${encodeURIComponent(input.id)}/corrections`
    // Photos are supplementary evidence on the same correction; they never
    // trigger recognition or generate nutrition values.
    const response = input.photos.length
      ? await http.post<unknown>(`${path}/photos`, lotCorrectionForm(payload, input.photos), {
          headers,
        })
      : await http.post<unknown>(path, payload, { headers })
    return readLotCorrection(response.data).item
  },
}
