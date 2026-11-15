export const mainAgent = {
  slug: 'main',
  label: '冰箱助手',
  description: '在同一对话中讨论食材、菜谱和家庭饮食需求。',
  greeting: '让冰箱里的每一份食物，都有好去处。',
} as const

export type AgentDefinition = typeof mainAgent
