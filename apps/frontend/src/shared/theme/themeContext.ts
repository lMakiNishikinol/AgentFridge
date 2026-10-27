import { createContext } from 'react'
import type { ThemePreference } from './theme'

export const ThemeContext = createContext<{
  theme: ThemePreference
  resolvedTheme: 'light' | 'dark'
  setTheme: (theme: ThemePreference) => void
} | null>(null)
