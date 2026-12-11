import { useCallback, useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { http } from '@/shared/api/http'
import {
  readinessFromResult,
  readyzPath,
  type ReadinessState,
} from '@/shared/api/readiness'

const POLL_MS = 60_000
const PROBE_TIMEOUT_MS = 4_000

/**
 * Lightweight operations probe. It polls `GET /readyz` once a minute and on
 * window focus, and stays independent of the SSE updates stream: readiness is
 * a hint, never a gate on business requests.
 */
export function useReadiness() {
  const [state, setState] = useState<ReadinessState>({
    status: 'offline',
    code: null,
    checkedAt: null,
  })
  const inFlight = useRef(false)

  const check = useCallback(async () => {
    if (inFlight.current) return
    inFlight.current = true
    const checkedAt = new Date().toISOString()
    try {
      const response = await axios.get(readyzPath(http.defaults.baseURL || '/api/v1'), {
        timeout: PROBE_TIMEOUT_MS,
        withCredentials: true,
      })
      setState(
        readinessFromResult({
          status: response.status,
          body: response.data,
          checkedAt,
        }),
      )
    } catch (error: unknown) {
      setState(
        readinessFromResult({
          status:
            axios.isAxiosError(error) && error.response
              ? error.response.status
              : null,
          body: axios.isAxiosError(error) ? error.response?.data : undefined,
          checkedAt,
        }),
      )
    } finally {
      inFlight.current = false
    }
  }, [])

  useEffect(() => {
    // The first probe is scheduled, not run in the effect body, so mounting
    // does not synchronously cascade a state update.
    const first = setTimeout(() => {
      void check()
    }, 0)
    const timer = setInterval(() => {
      void check()
    }, POLL_MS)
    const onFocus = () => {
      void check()
    }
    window.addEventListener('focus', onFocus)
    return () => {
      clearTimeout(first)
      clearInterval(timer)
      window.removeEventListener('focus', onFocus)
    }
  }, [check])

  return { ...state, retry: check }
}
