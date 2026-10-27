import { useState, type ReactNode } from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import UpdatesProvider from '@/app/providers/UpdatesProvider/UpdatesProvider'
import { createAppQueryClient } from '@/shared/query/createAppQueryClient'
import './AppProviders.module.css'

interface AppProvidersProps {
  children: ReactNode
  sessionScope?: string | null
}

export default function AppProviders({ children, sessionScope = null }: AppProvidersProps) {
  const [queryClient] = useState(createAppQueryClient)

  return (
    <QueryClientProvider client={queryClient}>
      <UpdatesProvider scopeId={sessionScope}>{children}</UpdatesProvider>
    </QueryClientProvider>
  )
}
