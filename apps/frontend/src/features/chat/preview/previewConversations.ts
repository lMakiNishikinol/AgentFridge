import type { Conversation } from '../types/chat.ts'

const examples = [
  ['a3f18c02', 'main', '冰箱里的食材，今晚怎么搭配？'],
  ['c7d402ab', 'main', '周末采购清单'],
  ['91e6b8d4', 'main', '剩下的番茄还能怎么用'],
  ['d21b47e9', 'health', '把少盐吃得更有滋味'],
  ['b5a706cf', 'health', '关于我的饮食偏好'],
] as const

export function makePreviewConversations(): Conversation[] {
  return examples.map(([id, agent, title], index) => ({
    id,
    agent,
    title,
    pinned: index === 0,
    updatedAt: new Date(Date.now() - index * 3_600_000).toISOString(),
    backendThreadId: null,
    messages: [
      { id: `${id}-user`, role: 'user', content: title, createdAt: new Date().toISOString() },
      {
        id: `${id}-assistant`,
        role: 'assistant',
        content:
          '我们可以从现有食材、保存时间和你的偏好开始，一起安排这一餐。\n\n这是用于查看布局的示例对话，没有读取真实库存、健康画像或调用云端助手。',
        createdAt: new Date().toISOString(),
      },
    ],
  }))
}
