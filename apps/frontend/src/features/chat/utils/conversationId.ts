export function isConversationId(value: unknown): value is string {
  return typeof value === 'string' && /^[a-f0-9]{8}$/.test(value)
}

export function createConversationId(
  existing: Iterable<string>,
  random: () => number = () => crypto.getRandomValues(new Uint32Array(1))[0]!,
): string {
  const occupied = new Set(existing)
  for (let attempt = 0; attempt < 32; attempt += 1) {
    const id = (random() >>> 0).toString(16).padStart(8, '0')
    if (!occupied.has(id)) return id
  }
  throw new Error('CONVERSATION_ID_COLLISION')
}

export function conversationPath(agent: string, id: string): string {
  return `/chat/${encodeURIComponent(agent)}/${encodeURIComponent(id)}`
}
