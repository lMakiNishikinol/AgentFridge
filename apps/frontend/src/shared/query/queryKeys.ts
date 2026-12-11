// scopeId is an opaque identity/session scope supplied by the future session feature.
// It isolates client caches and never serves as backend authorization.
const scope = (scopeId: string) => ['sessionScope', scopeId] as const
const tasks = (scopeId: string) => [...scope(scopeId), 'tasks'] as const
const proposals = (scopeId: string) => [...scope(scopeId), 'proposals'] as const
const experiments = (scopeId: string) => [...scope(scopeId), 'experiments'] as const

export const queryKeys = {
  session: ['session'] as const,
  scope,
  inventory: (scopeId: string) => [...scope(scopeId), 'inventory'] as const,
  foodEvents: (scopeId: string) => [...scope(scopeId), 'foodEvents'] as const,
  profile: (scopeId: string) => [...scope(scopeId), 'profile'] as const,
  modelSettings: (scopeId: string) => [...scope(scopeId), 'settings', 'models'] as const,
  recipes: (scopeId: string) => [...scope(scopeId), 'recipes'] as const,
  tasks,
  task: (scopeId: string, taskId: string) => [...tasks(scopeId), taskId] as const,
  proposals,
  proposal: (scopeId: string, resultRef: string) => [...proposals(scopeId), resultRef] as const,
  experiments,
  experiment: (scopeId: string, experimentRef: string) =>
    [...experiments(scopeId), 'detail', experimentRef] as const,
  conversations: (scopeId: string) => [...scope(scopeId), 'conversations'] as const,
  conversation: (scopeId: string, agent: string, id: string) =>
    [...scope(scopeId), 'conversation', agent, id] as const,
}
