import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react'
import { ThemeContext } from '@/shared/theme/themeContext'
import {
  normalizeTheme,
  readThemePreference,
  resolveTheme,
  themeStorageKey,
  type ThemePreference,
} from '@/shared/theme/theme'
import './ThemeProvider.module.css'

function subscribeSystemTheme(listener: () => void) {
  const media = matchMedia('(prefers-color-scheme: dark)')
  media.addEventListener('change', listener)
  return () => media.removeEventListener('change', listener)
}
const getSystemTheme = () => matchMedia('(prefers-color-scheme: dark)').matches

export default function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, updateTheme] = useState<ThemePreference>(readThemePreference)
  const systemDark = useSyncExternalStore(subscribeSystemTheme, getSystemTheme, () => false)
  const resolvedTheme = resolveTheme(theme, systemDark)
  const setTheme = useCallback((next: ThemePreference) => {
    updateTheme(next)
    try {
      localStorage.setItem(themeStorageKey, next)
    } catch {
      /* In-memory theme still works. */
    }
  }, [])
  useLayoutEffect(() => {
    const root = document.documentElement
    root.classList.toggle('dark', resolvedTheme === 'dark')
    root.classList.toggle('light', resolvedTheme === 'light')
    root.dataset.theme = theme
  }, [resolvedTheme, theme])
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === themeStorageKey || event.key === null)
        updateTheme(normalizeTheme(event.newValue))
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])
  const value = useMemo(
    () => ({ theme, resolvedTheme, setTheme }),
    [theme, resolvedTheme, setTheme],
  )
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}
