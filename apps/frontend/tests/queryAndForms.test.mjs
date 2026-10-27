import assert from 'node:assert/strict'
import { test } from 'node:test'
import axios from 'axios'
import { z } from 'zod'
import { zodResolver } from '@hookform/resolvers/zod'
import { createAppQueryClient, shouldRetryQuery } from '../src/shared/query/createAppQueryClient.ts'
import { cn } from '../src/shared/utils/cn.ts'

test('query retries are bounded and never repeat permission, validation, or conflict responses', () => {
  for (const status of [400, 401, 403, 404, 409, 413, 415, 422, 429]) {
    assert.equal(shouldRetryQuery(0, { isAxiosError: true, response: { status } }), false)
  }
  assert.equal(shouldRetryQuery(0, { isAxiosError: true, response: { status: 503 } }), true)
  assert.equal(shouldRetryQuery(2, { isAxiosError: true, response: { status: 503 } }), false)
  assert.equal(shouldRetryQuery(0, { isAxiosError: true }), true)
  assert.equal(shouldRetryQuery(0, new axios.CanceledError()), false)
  assert.equal(shouldRetryQuery(0, new Error('programming error')), false)
})

test('server mutations are not automatically replayed', async () => {
  const client = createAppQueryClient()
  let calls = 0
  const mutation = client.getMutationCache().build(client, {
    mutationFn: async () => { calls += 1; throw new Error('unknown write outcome') },
  })
  await assert.rejects(mutation.execute(undefined), /unknown write outcome/)
  assert.equal(calls, 1)
  client.clear()
})

test('RHF resolver exposes field errors and preserves Zod input/output transformations', async () => {
  const schema = z.object({ message: z.string().trim().min(1, '请输入内容') })
  const resolve = zodResolver(schema)
  const options = { criteriaMode: 'firstError', fields: {}, shouldUseNativeValidation: false }
  const invalid = await resolve({ message: '   ' }, undefined, options)
  assert.equal(invalid.errors.message.message, '请输入内容')
  const valid = await resolve({ message: '  test  ' }, undefined, options)
  assert.deepEqual(valid.values, { message: 'test' })
  assert.deepEqual(valid.errors, {})
})

test('class composition allows callers to override conflicting Tailwind utilities', () => {
  assert.equal(cn('h-10 px-4', false, { 'px-2': true }, 'h-12'), 'px-2 h-12')
})
