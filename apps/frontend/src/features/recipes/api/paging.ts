import { ApiResponseError } from '../../../shared/api/apiResponse.ts'

export interface CursorPage<T> {
  items: T[]
  next_cursor: string | null
  recipes_version: number
}

/**
 * Walks the server cursor for one filter snapshot. The first request always
 * passes `cursor: null`, so a changed filter (a new query key) restarts paging
 * instead of continuing another filter's cursor.
 */
export async function collectCursorPages<T>(
  fetchPage: (cursor: string | null) => Promise<CursorPage<T>>,
): Promise<T[]> {
  const items: T[] = []
  let cursor: string | null = null
  let version: number | null = null
  do {
    const page = await fetchPage(cursor)
    // A version bump between pages means a write landed mid-read; the mixed
    // snapshot is dropped and the next read (after invalidation) starts over.
    if (version !== null && page.recipes_version !== version)
      throw new ApiResponseError('VERSION_CONFLICT', '')
    version = page.recipes_version
    items.push(...page.items)
    cursor = page.next_cursor
  } while (cursor)
  return items
}
