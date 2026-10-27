import type { ReactNode } from 'react'
import { useUpdatesStream } from '@/shared/hooks/useUpdatesStream'
import './UpdatesProvider.module.css'

interface UpdatesProviderProps {
  scopeId: string | null
  children: ReactNode
  onConnectionIssue?: () => void
}

export default function UpdatesProvider({
  scopeId,
  children,
  onConnectionIssue,
}: UpdatesProviderProps) {
  useUpdatesStream(scopeId, onConnectionIssue)
  return children
}
