import assert from 'node:assert/strict'
import { test } from 'node:test'
import axios, { AxiosError } from 'axios'
import { z } from 'zod'
import { normalizeTheme, readThemePreference, resolveTheme } from '../src/shared/theme/theme.ts'
import {
  apiFailure,
  ApiResponseError,
  readApiData,
  requestErrorMessage,
} from '../src/shared/api/apiResponse.ts'
import { installSessionHttp } from '../src/shared/api/sessionHttp.ts'
import { connectUpdates } from '../src/shared/api/connectUpdates.ts'
import { readTaskResponse, taskStateLabels } from '../src/features/tasks/api/taskProtocol.ts'

test('theme accepts only its three preferences and resolves system changes', () => {
  assert.equal(normalizeTheme('light'), 'light')
  assert.equal(normalizeTheme('dark'), 'dark')
  for (const input of [null, undefined, 'Dark', 'dark injected-class', 42, 'system'])
    assert.equal(normalizeTheme(input), 'system')
  assert.equal(resolveTheme('system', true), 'dark')
  assert.equal(resolveTheme('system', false), 'light')
  assert.equal(resolveTheme('light', true), 'light')
  assert.equal(resolveTheme('dark', false), 'dark')
})

test('theme storage failures fall back without breaking the application', () => {
  assert.equal(readThemePreference({ getItem: () => 'dark' }), 'dark')
  assert.equal(
    readThemePreference({
      getItem: () => {
        throw new Error('storage blocked')
      },
    }),
    'system',
  )
})

test('API failures retain code and trace without rendering internal server messages', () => {
  const body = {
    ok: false,
    request_id: 'request-read',
    data: null,
    error: {
      code: 'UPSTREAM_UNAVAILABLE',
      message: 'private SQL details',
      details: { retry: true },
    },
  }
  let failure
  try {
    readApiData(body, z.object({}))
  } catch (error) {
    failure = error
  }
  assert.equal(failure instanceof ApiResponseError, true)
  assert.equal(apiFailure(failure).requestId, 'request-read')
  assert.equal(requestErrorMessage(failure).includes('private'), false)
  const httpFailure = new AxiosError('internal', undefined, undefined, undefined, {
    data: body,
    status: 503,
  })
  assert.equal(apiFailure(httpFailure).code, 'UPSTREAM_UNAVAILABLE')
})

test('inconsistent envelopes are rejected instead of becoming empty successes', () => {
  for (const body of [
    { ok: true, request_id: 'request', error: null },
    { ok: true, request_id: 'request', data: {}, error: { code: 'BAD' } },
    { ok: false, request_id: 'request', data: {}, error: { code: 'BAD', message: '' } },
  ])
    assert.throws(() => readApiData(body, z.unknown()))
})

test('CSRF injection applies to writes, skips login/reads, preserves explicit headers, and cleans up', async () => {
  const seen = []
  const client = axios.create({
    adapter: async (config) => {
      seen.push({ url: config.url, csrf: config.headers.get('X-CSRF-Token') })
      return { config, status: 200, statusText: 'OK', headers: {}, data: {} }
    },
  })
  const dispose = installSessionHttp(client, {
    getCsrfToken: () => 'server-token',
    onUnauthorized: () => assert.fail(),
  })
  await client.get('/inventory')
  await client.post('/session')
  await client.post('/session/logout')
  await client.post('/write-fixture', {}, { headers: { 'X-CSRF-Token': 'explicit-token' } })
  assert.deepEqual(
    seen.map((value) => value.csrf),
    [undefined, undefined, 'server-token', 'explicit-token'],
  )
  dispose()
  await client.post('/session/logout')
  assert.equal(seen.at(-1).csrf, undefined)
})

test('only protected 401 responses invalidate auth; 403 and login failures are not replayed', async () => {
  let expired = 0
  let calls = 0
  const client = axios.create({
    adapter: async (config) => {
      calls += 1
      throw new AxiosError('rejected', undefined, config, undefined, {
        config,
        status: config.url.includes('forbidden') ? 403 : 401,
        statusText: 'Rejected',
        headers: {},
        data: {},
      })
    },
  })
  const dispose = installSessionHttp(client, {
    getCsrfToken: () => null,
    onUnauthorized: () => {
      expired += 1
    },
  })
  for (const url of ['/profile', '/forbidden', '/session', '/api/v1/session?read=1'])
    await assert.rejects(client.get(url))
  assert.equal(expired, 1)
  assert.equal(calls, 4)
  dispose()
})

test('SSE errors request a session check but disposed connections do not', () => {
  const source = new EventTarget()
  source.readyState = 0
  source.close = () => {}
  let checks = 0
  const close = connectUpdates({
    url: '/updates',
    createEventSource: () => source,
    onEvent: () => {},
    onConnectionIssue: () => {
      checks += 1
    },
  })
  source.dispatchEvent(new Event('error'))
  assert.equal(checks, 1)
  close()
  source.dispatchEvent(new Event('error'))
  assert.equal(checks, 1)
})

const failedTask = {
  ok: true,
  request_id: 'query-chain',
  error: null,
  data: {
    request_id: 'original-chain',
    kind: 'chat',
    state: 'failed',
    result: null,
    error: { code: 'UPSTREAM_TIMEOUT', message: 'private upstream data' },
    attempt: 1,
    updated_at: '2026-10-27T12:00:00Z',
  },
}

test('a successful W09 query preserves failed task state and both request IDs', () => {
  const task = readTaskResponse(failedTask)
  assert.equal(task.data.state, 'failed')
  assert.equal(task.data.request_id, 'original-chain')
  assert.equal(task.queryRequestId, 'query-chain')
  assert.equal(taskStateLabels[task.data.state], '任务未能完成')
})

test('task enum validation rejects illegal case and does not turn waiting/retry states into success', () => {
  for (const state of ['FAILED', 'running ', 'unknown'])
    assert.throws(() => readTaskResponse({ ...failedTask, data: { ...failedTask.data, state } }))
  assert.equal(
    readTaskResponse({ ...failedTask, data: { ...failedTask.data, state: 'waiting_user' } }).data
      .state,
    'waiting_user',
  )
  assert.equal(taskStateLabels.retryable, '等待服务端恢复')
})
