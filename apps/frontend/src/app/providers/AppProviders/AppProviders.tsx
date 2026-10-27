import { useState, type ReactNode } from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import SessionRuntime from '@/app/providers/SessionRuntime/SessionRuntime'
import ThemeProvider from '@/app/providers/ThemeProvider/ThemeProvider'
import { createAppQueryClient } from '@/shared/query/createAppQueryClient'
import './AppProviders.module.css'

interface AppProvidersProps {
  children: ReactNode
}

export default function AppProviders({ children }: AppProvidersProps) {
  const [queryClient] = useState(createAppQueryClient)

  return (
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <SessionRuntime>{children}</SessionRuntime>
      </QueryClientProvider>
    </ThemeProvider>
  )
}
