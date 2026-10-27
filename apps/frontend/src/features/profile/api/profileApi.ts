import { z } from 'zod'
import { http } from '@/shared/api/http'
import { readApiData } from '@/shared/api/apiResponse'

const profileSchema = z.object({
  profile_version: z.number().int().nonnegative(),
  explicit_preferences: z.unknown(),
  restrictions: z.unknown(),
  targets: z.unknown(),
  inferred: z.unknown(),
  sources: z.unknown(),
})

// Household identity comes exclusively from the server-side session Cookie.
export async function getProfile(signal?: AbortSignal) {
  const response = await http.get<unknown>('/profile', { signal })
  return readApiData(response.data, profileSchema)
}
