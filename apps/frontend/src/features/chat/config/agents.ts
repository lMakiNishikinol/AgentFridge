export const agents = [
  {
    slug: 'main',
    name: '主助手',
    label: '冰箱主助手',
    description: '食材、菜谱与日常灵感',
    greeting: '让冰箱里的每一份食物，都有好去处。',
  },
  {
    slug: 'health',
    name: '健康助手',
    label: '健康助手',
    description: '饮食偏好与健康管理',
    greeting: '从好好吃饭开始，照顾每一天。',
  },
] as const

export const defaultAgentSlug = 'main'
export type AgentDefinition = (typeof agents)[number]

export function findAgent(slug: string | undefined): AgentDefinition | undefined {
  return agents.find((agent) => agent.slug === slug)
}
