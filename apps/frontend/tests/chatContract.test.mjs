import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { acceptedSchema, chatRequestSchema } from '../src/features/chat/api/chatProtocol.ts'

const fixtures = JSON.parse(readFileSync(new URL(
  '../../../packages/bridge-contracts/fixtures/business_v0.2.json', import.meta.url,
), 'utf8'))

test('shared W08 packet preserves health selection and both conversation identifiers', () => {
  const request = chatRequestSchema.parse(fixtures.chat)
  assert.equal(request.agent, 'health')
  const existing = { ...request, route_id: '1234abcd', thread_id: 'thread_1',
    reply_to_request_id: 'previous_request' }
  assert.deepEqual(chatRequestSchema.parse(existing), existing)
  const accepted = { request_id: 'request_1', task_id: 'task_1', thread_id: 'thread_1',
    agent: 'health', route_id: '1234abcd', state: 'queued' }
  assert.deepEqual(acceptedSchema.parse(accepted), accepted)
  assert.equal(acceptedSchema.safeParse({ ...accepted, state: 'succeeded' }).success, false)
  assert.equal(acceptedSchema.safeParse({ ...accepted, route_id: 'not-a-route' }).success, false)
})

test('shared malformed W08 packets fail before HTTP submission', () => {
  for (const input of fixtures.negative_chat_inputs) {
    assert.equal(chatRequestSchema.safeParse(input).success, false)
  }
})
