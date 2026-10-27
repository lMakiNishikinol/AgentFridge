import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  createConversationId,
  isConversationId,
  conversationPath,
} from '../src/features/chat/utils/conversationId.ts'
import { agents, defaultAgentSlug, findAgent } from '../src/features/chat/config/agents.ts'
import { profileValues } from '../src/features/profile/utils/profileValues.ts'
import {
  previewChatGateway,
  resetPreviewConversations,
} from '../src/features/chat/preview/previewChatGateway.ts'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { resetSessionData } from '../src/shared/query/resetSessionData.ts'
import { queryKeys } from '../src/shared/query/queryKeys.ts'

test('logout notifies active session observers and removes household data', () => {
  const client = new QueryClient()
  client.setQueryData(queryKeys.session, { authenticated: true })
  client.setQueryData(queryKeys.profile('household'), { private: 'fixture' })
  const observer = new QueryObserver(client, { queryKey: queryKeys.session, staleTime: Infinity })
  const notifications = []
  const unsubscribe = observer.subscribe((result) => notifications.push(result.data.authenticated))
  resetSessionData(client, { authenticated: false })
  assert.equal(observer.getCurrentResult().data.authenticated, false)
  assert.equal(notifications.at(-1), false)
  assert.equal(client.getQueryData(queryKeys.profile('household')), undefined)
  unsubscribe()
  client.clear()
})

test('conversation IDs contain eight lowercase hexadecimal characters including leading zeroes', () => {
  assert.equal(
    createConversationId([], () => 1),
    '00000001',
  )
  assert.equal(
    createConversationId([], () => 0xffffffff),
    'ffffffff',
  )
  assert.equal(isConversationId('0e91ab2f'), true)
  for (const value of ['', '123', 'ABCDEFGH', '123456789', 'xy123456', '../login', null, 12345678])
    assert.equal(isConversationId(value), false)
})

test('ID collisions are regenerated and repeated collisions fail after bounded attempts', () => {
  const values = [1, 2]
  assert.equal(
    createConversationId(['00000001'], () => values.shift()),
    '00000002',
  )
  let attempts = 0
  assert.throws(
    () =>
      createConversationId(['00000000'], () => {
        attempts += 1
        return 0
      }),
    /COLLISION/,
  )
  assert.equal(attempts, 32)
})

test('agent registry defaults to main and rejects unknown names', () => {
  assert.equal(defaultAgentSlug, 'main')
  assert.equal(findAgent('health').slug, 'health')
  assert.equal(findAgent('missing'), undefined)
  assert.equal(new Set(agents.map((agent) => agent.slug)).size, agents.length)
  assert.equal(conversationPath('health', '12ab34cd'), '/chat/health/12ab34cd')
})

test('profile values preserve unknown, empty and zero without fabricated targets', () => {
  assert.deepEqual(profileValues(null), ['待补充'])
  assert.deepEqual(profileValues([]), ['暂无记录'])
  assert.deepEqual(profileValues(0), ['0'])
  assert.deepEqual(profileValues({ sodium: '0.00' }), ['钠：0.00'])
})

test('preview chat creates unique route IDs, preserves follow-ups and isolates agents', async () => {
  const storage = new Map()
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable: true,
    value: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
  })
  resetPreviewConversations()
  const before = await previewChatGateway.list()
  const conversation = await previewChatGateway.send({ agent: 'health', message: '新的健康对话' })
  assert.equal(isConversationId(conversation.id), true)
  assert.equal(
    before.some((entry) => entry.id === conversation.id),
    false,
  )
  assert.equal((await previewChatGateway.list()).length, before.length + 1)
  assert.equal(await previewChatGateway.get('main', conversation.id), null)
  const next = await previewChatGateway.send({
    agent: 'health',
    conversationId: conversation.id,
    message: '继续补充',
  })
  assert.equal(next.id, conversation.id)
  assert.equal(next.messages.length, 4)
  assert.equal(conversation.messages.length, 2)
  assert.match(next.messages[3].content, /界面预览/)
  await previewChatGateway.pin('health', conversation.id)
  assert.equal((await previewChatGateway.get('health', conversation.id)).pinned, true)
  await assert.rejects(
    previewChatGateway.send({
      agent: 'main',
      conversationId: conversation.id,
      message: 'wrong agent',
    }),
    /NOT_FOUND/,
  )
  storage.clear()
  resetPreviewConversations()
})
