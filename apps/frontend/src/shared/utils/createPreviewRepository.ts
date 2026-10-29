import type { z } from 'zod'
import { getPreviewGeneration, readSessionValue, writeSessionValue } from './previewStorage.ts'

/** Session-only synthetic data. A logout generation also invalidates the memory fallback. */
export function createPreviewRepository<T>(key: string, schema: z.ZodType<T>, seed: () => T) {
  let memory: T | undefined
  let generation = -1
  function read(): T {
    if (generation !== getPreviewGeneration()) {
      generation = getPreviewGeneration()
      memory = undefined
    }
    if (memory !== undefined) return structuredClone(memory)
    const raw = readSessionValue(key)
    if (raw) {
      try {
        const result = schema.safeParse(JSON.parse(raw))
        if (result.success) memory = result.data
      } catch {
        /* Invalid development data is replaced with a synthetic seed. */
      }
    }
    memory ??= seed()
    return structuredClone(memory)
  }
  function write(value: T) {
    memory = schema.parse(value)
    generation = getPreviewGeneration()
    writeSessionValue(key, JSON.stringify(memory))
  }
  return { read, write }
}
