import type { ReactNode } from 'react'
import { useUpdatesStream } from '@/shared/hooks/useUpdatesStream'
import './UpdatesProvider.module.css'

interface UpdatesProviderProps {
  scopeId: string | null
  children: ReactNode
}

export default function UpdatesProvider({ scopeId, children }: UpdatesProviderProps) {
  useUpdatesStream(scopeId)
  return children
}
