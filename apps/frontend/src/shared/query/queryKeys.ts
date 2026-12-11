// scopeId is an opaque identity/session scope supplied by the future session feature.
// It isolates client caches and never serves as backend authorization.
const scope = (scopeId: string) => ['sessionScope', scopeId] as const
const tasks = (scopeId: string) => [...scope(scopeId), 'tasks'] as const
const proposals = (scopeId: string) => [...scope(scopeId), 'proposals'] as const
const experiments = (scopeId: string) => [...scope(scopeId), 'experiments'] as const
// 食材事件：列表/详情都挂在这个前缀下，invalidateUpdates 失效前缀即可覆盖。
const foodEvents = (scopeId: string) => [...scope(scopeId), 'foodEvents'] as const
// 菜谱列表：q/status 也是 key 的一部分，筛选变化即开始新的游标遍历。
const recipeListRoot = (scopeId: string) =>
  [...scope(scopeId), 'recipes', 'list'] as const

export const queryKeys = {
  session: ['session'] as const,
  scope,
  inventory: (scopeId: string) => [...scope(scopeId), 'inventory'] as const,
  foodEvents,
  foodEventList: (scopeId: string, state: string) =>
    [...foodEvents(scopeId), 'list', state] as const,
  foodEvent: (scopeId: string, eventId: string) =>
    [...foodEvents(scopeId), 'detail', eventId] as const,
  foodEventPendingList: (scopeId: string, eventId: string) =>
    [...foodEvents(scopeId), 'pendingList', eventId] as const,
  profile: (scopeId: string) => [...scope(scopeId), 'profile'] as const,
  modelSettings: (scopeId: string) => [...scope(scopeId), 'settings', 'models'] as const,
  recipes: (scopeId: string) => [...scope(scopeId), 'recipes'] as const,
  recipeListRoot,
  recipeList: (scopeId: string, q: string, status: string) =>
    [...recipeListRoot(scopeId), q, status] as const,
  recipe: (scopeId: string, recipeId: string) =>
    [...scope(scopeId), 'recipes', 'detail', recipeId] as const,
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
