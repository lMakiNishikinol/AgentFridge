export type ThemePreference = 'light' | 'dark' | 'system'
export const themeStorageKey = 'agentfridge.theme'

export function normalizeTheme(value: unknown): ThemePreference {
  return value === 'light' || value === 'dark' ? value : 'system'
}

export function resolveTheme(preference: ThemePreference, systemDark: boolean): 'light' | 'dark' {
  return preference === 'system' ? (systemDark ? 'dark' : 'light') : preference
}

export function readThemePreference(storage?: Pick<Storage, 'getItem'>): ThemePreference {
  try {
    return normalizeTheme((storage ?? localStorage).getItem(themeStorageKey))
  } catch {
    return 'system'
  }
}
