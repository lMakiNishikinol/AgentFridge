import { http } from '@/shared/api/http'
import { readProfile, type ProfileData } from './profileProtocol'

export type { ProfileData, HealthTargetData } from './profileProtocol'

// Household identity comes exclusively from the server-side session Cookie.
export async function getProfile(signal?: AbortSignal): Promise<ProfileData> {
  const response = await http.get<unknown>('/profile', { signal })
  return readProfile(response.data)
}
