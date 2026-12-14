import assert from 'node:assert/strict'
import { test } from 'node:test'
import { manageConversations } from '../src/features/chat/utils/manageConversations.ts'
import {
  previewChatGateway,
  resetPreviewConversations,
} from '../src/features/chat/preview/previewChatGateway.ts'

test('a failed conversation does not stop the batch or repeat successful writes', async () => {
  resetPreviewConversations()
  const conversations = (await previewChatGateway.list()).slice(0, 3)
  const failure = new Error('VERSION_CONFLICT')
  const calls = []
  const progress = []
  const gateway = {
    manage: async (conversation, action, folderId) => {
      calls.push([conversation.id, conversation.version, action, folderId])
      if (conversation.id === conversations[1].id) throw failure
    },
  }
  const result = await manageConversations(
    gateway, conversations, 'move', 'folder-test', (completed) => progress.push(completed),
  )
  assert.deepEqual(result.succeeded, [conversations[0].id, conversations[2].id])
  assert.equal(result.failed.length, 1)
  assert.equal(result.failed[0].conversation, conversations[1])
  assert.equal(result.failed[0].error, failure)
  assert.deepEqual(progress, [1, 2, 3])
  assert.deepEqual(calls, conversations.map((item) => [item.id, item.version, 'move', 'folder-test']))

  const retried = []
  await manageConversations({ manage: async (item) => { retried.push(item.id) } },
    result.failed.map(({ conversation }) => conversation), 'move', 'folder-test')
  assert.deepEqual(retried, [conversations[1].id])
})

test('batch move and recoverable deletion preserve archived state, messages and other conversations', async () => {
  resetPreviewConversations()
  const seed = await previewChatGateway.list()
  await previewChatGateway.manage(seed[0], 'archive')
  const original = structuredClone(await previewChatGateway.list())
  const selectedIds = original.slice(0, 2).map((item) => item.id)
  const selected = (await previewChatGateway.list()).filter((item) => selectedIds.includes(item.id))
  const moved = await manageConversations(previewChatGateway, selected, 'move', 'folder-test')
  assert.equal(moved.failed.length, 0)
  const movedRows = (await previewChatGateway.list()).filter((item) => selectedIds.includes(item.id))
  assert.ok(movedRows.every((item) => item.folderId === 'folder-test'))
  const deleted = await manageConversations(previewChatGateway, movedRows, 'delete')
  assert.equal(deleted.failed.length, 0)
  const rows = await previewChatGateway.list()
  for (const item of rows.filter((row) => selectedIds.includes(row.id))) {
    assert.ok(item.deletedAt)
    assert.equal(item.folderId, 'folder-test')
    assert.deepEqual(item.messages, original.find((row) => row.id === item.id).messages)
    await previewChatGateway.manage(item, 'restore')
  }
  assert.deepEqual(rows.find((item) => item.id === original[2].id), original[2])
  const restored = await previewChatGateway.get('main', original[0].id)
  assert.equal(restored.archived, true)
  assert.equal(restored.deletedAt, null)
  assert.equal(restored.folderId, 'folder-test')
  resetPreviewConversations()
})
