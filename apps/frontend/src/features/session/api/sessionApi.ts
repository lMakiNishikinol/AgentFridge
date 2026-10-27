import axios from 'axios'
import { z } from 'zod'
import { http } from '@/shared/api/http'
import { readApiData } from '@/shared/api/apiResponse'

const sessionSchema = z.object({
  csrf_token: z.string().min(1),
  household: z.object({ name: z.string() }),
})

export interface SessionView {
  authenticated: boolean
  mode: 'api' | 'preview'
  householdName: string
  csrfToken: string | null
}

export interface LoginValues {
  account: string
  password: string
}
export const anonymousSession: SessionView = {
  authenticated: false,
  mode: 'api',
  householdName: '家庭空间',
  csrfToken: null,
}
export const previewSession: SessionView = {
  authenticated: true,
  mode: 'preview',
  householdName: '家庭空间',
  csrfToken: null,
}

function toSession(body: unknown): SessionView {
  const data = readApiData(body, sessionSchema)
  return {
    authenticated: true,
    mode: 'api',
    householdName: data.household.name,
    csrfToken: data.csrf_token,
  }
}

export async function getSession(signal?: AbortSignal): Promise<SessionView> {
  try {
    const response = await http.get<unknown>('/session', { signal, timeout: 3_500 })
    return toSession(response.data)
  } catch (error: unknown) {
    if (axios.isAxiosError(error) && error.response?.status === 401) return anonymousSession
    throw error
  }
}

export async function loginSession(values: LoginValues): Promise<SessionView> {
  const response = await http.post<unknown>('/session', values)
  return toSession(response.data)
}

export async function logoutSession(csrfToken: string | null): Promise<void> {
  const response = await http.post<unknown>('/session/logout', undefined, {
    headers: csrfToken ? { 'X-CSRF-Token': csrfToken } : {},
  })
  readApiData(response.data, z.object({ logged_out: z.literal(true) }))
}
