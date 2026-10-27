import assert from 'node:assert/strict'
import { test } from 'node:test'
import { QueryClient } from '@tanstack/react-query'
import { connectUpdates } from '../src/shared/api/connectUpdates.ts'
import { parseUpdatesEvent } from '../src/shared/api/updatesEvents.ts'
import { invalidateUpdates } from '../src/shared/query/invalidateUpdates.ts'
import { queryKeys } from '../src/shared/query/queryKeys.ts'
import { subscribeUpdates } from '../src/shared/query/subscribeUpdates.ts'

class TestEventSource extends EventTarget {
  readyState = 0
  closeCount = 0
  close() { this.readyState = 2; this.closeCount += 1 }
  emit(type, data) {
    this.dispatchEvent(data === undefined ? new Event(type) : new MessageEvent(type, { data }))
  }
}

const taskUpdate = { task_id: 'task-a', request_id: 'request-a', state: 'succeeded' }

test('SSE validates unknown JSON and accepts only valid task notifications', () => {
  assert.deepEqual(parseUpdatesEvent('task.updated', JSON.stringify(taskUpdate)), {
    type: 'task.updated', data: taskUpdate,
  })
  for (const data of ['broken', 'null', '[]', '{}', JSON.stringify({ ...taskUpdate, state: 'made-up' })]) {
    assert.equal(parseUpdatesEvent('task.updated', data), null)
  }
  assert.equal(parseUpdatesEvent('profile.updated', 'null'), null)
  assert.deepEqual(parseUpdatesEvent('inventory.updated', '{}'), { type: 'inventory.updated', data: {} })
})

test('native reconnect reuses one source, refreshes on every open, and retains credentials', () => {
  const source = new TestEventSource()
  const statuses = []
  const events = []
  let connections = 0
  let opens = 0
  const close = connectUpdates({
    url: '/api/v1/updates',
    createEventSource(url, options) {
      assert.equal(url, '/api/v1/updates')
      assert.equal(options.withCredentials, true)
      connections += 1
      return source
    },
    onOpen: () => { opens += 1 },
    onEvent: (event) => events.push(event),
    onStatusChange: (status) => statuses.push(status),
  })
  source.emit('open')
  source.emit('task.updated', JSON.stringify(taskUpdate))
  source.emit('error')
  source.emit('open')
  assert.equal(connections, 1)
  assert.equal(opens, 2)
  assert.equal(events.length, 1)
  assert.deepEqual(statuses, ['connecting', 'open', 'reconnecting', 'open'])
  close()
  close()
  source.emit('task.updated', JSON.stringify(taskUpdate))
  source.emit('open')
  assert.equal(source.closeCount, 1)
  assert.equal(events.length, 1)
  assert.equal(opens, 2)
})

test('malformed SSE messages request recovery without passing untrusted payloads', () => {
  const source = new TestEventSource()
  let invalid = 0
  const close = connectUpdates({
    url: '/api/v1/updates',
    createEventSource: () => source,
    onEvent: () => assert.fail('invalid notification reached the cache'),
    onInvalidMessage: () => { invalid += 1 },
  })
  source.emit('task.updated', '{')
  source.emit('inventory.updated', '[]')
  assert.equal(invalid, 2)
  close()
})

test('task hints invalidate the intended task without replacing data or crossing identity scopes', async () => {
  const client = new QueryClient()
  const taskA = queryKeys.task('user-a', 'task-a')
  const otherTask = queryKeys.task('user-a', 'task-b')
  const otherUser = queryKeys.task('user-b', 'task-a')
  for (const key of [taskA, otherTask, otherUser]) client.setQueryData(key, { state: 'running' })
  await invalidateUpdates(client, 'user-a', { type: 'task.updated', data: taskUpdate })
  assert.equal(client.getQueryState(taskA).isInvalidated, true)
  assert.equal(client.getQueryState(otherTask).isInvalidated, false)
  assert.equal(client.getQueryState(otherUser).isInvalidated, false)
  assert.equal(client.getQueryData(taskA).state, 'running')
  client.clear()
})

test('snapshot changes invalidate affected proposal views and preserve other families', async () => {
  const client = new QueryClient()
  const inventory = queryKeys.inventory('user-a')
  const proposal = queryKeys.proposal('user-a', 'proposal-a')
  const otherInventory = queryKeys.inventory('user-b')
  for (const key of [inventory, proposal, otherInventory]) client.setQueryData(key, { version: 1 })
  await invalidateUpdates(client, 'user-a', { type: 'inventory.updated', data: { inventory_version: 2 } })
  assert.equal(client.getQueryState(inventory).isInvalidated, true)
  assert.equal(client.getQueryState(proposal).isInvalidated, true)
  assert.equal(client.getQueryState(otherInventory).isInvalidated, false)
  assert.equal(client.getQueryData(inventory).version, 1)
  client.clear()
})

test('reconnect invalidates current snapshots and unsubscribe closes the stream and removes scoped data', () => {
  const client = new QueryClient()
  const source = new TestEventSource()
  const current = queryKeys.profile('user-a')
  const other = queryKeys.profile('user-b')
  client.setQueryData(current, { profile_version: 1 })
  client.setQueryData(other, { profile_version: 9 })
  const close = subscribeUpdates({
    client, scopeId: 'user-a', url: '/api/v1/updates', createEventSource: () => source,
  })
  source.emit('open')
  assert.equal(client.getQueryState(current).isInvalidated, true)
  assert.equal(client.getQueryState(other).isInvalidated, false)
  close()
  assert.equal(source.closeCount, 1)
  assert.equal(client.getQueryData(current), undefined)
  assert.deepEqual(client.getQueryData(other), { profile_version: 9 })
  source.emit('profile.updated', '{}')
  assert.equal(client.getQueryData(current), undefined)
  client.clear()
})
