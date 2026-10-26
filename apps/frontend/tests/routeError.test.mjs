import assert from 'node:assert/strict'
import { test } from 'node:test'
import { getRouteErrorDetails, isAppRouteError } from '../src/shared/utils/routeError.ts'

const displayError = {
  kind: 'appRouteError',
  status: 503,
  title: '服务暂时不可用',
  message: '请稍后再试。',
  retryable: true,
  requestId: 'req_test',
}

test('accepts a complete display error and preserves its public fields', () => {
  assert.equal(isAppRouteError(displayError), true)
  assert.deepEqual(getRouteErrorDetails(displayError), displayError)
  assert.equal(isAppRouteError({ ...displayError, requestId: undefined }), true)
})

test('rejects invalid status values and malformed display fields', () => {
  for (const status of [200, 399, 600, NaN, Infinity, 500.5, '503']) {
    assert.equal(isAppRouteError({ ...displayError, status }), false)
  }
  for (const patch of [
    { kind: 'Error' }, { title: '' }, { title: ' ' }, { message: 123 },
    { message: '' }, { retryable: 'true' }, { requestId: 123 },
  ]) {
    assert.equal(isAppRouteError({ ...displayError, ...patch }), false)
  }
})

test('arbitrary thrown values fall back without exposing their contents', () => {
  for (const error of [null, undefined, 42, true, Symbol('private'), 'private', [], { message: 'private' }]) {
    assert.equal(isAppRouteError(error), false)
    const details = getRouteErrorDetails(error)
    assert.equal(details.status, 500)
    assert.equal(details.retryable, true)
    assert.equal(JSON.stringify(details).includes('private'), false)
  }
})

test('native Error messages and stacks are not rendered as public text', () => {
  const details = getRouteErrorDetails(new Error('private database connection details'))
  assert.equal(details.status, 500)
  assert.equal(JSON.stringify(details).includes('private'), false)
})

test('router response 404 becomes a non-retryable not-found error', () => {
  const details = getRouteErrorDetails({
    status: 404, statusText: 'private', internal: false, data: { secret: 'private' },
  })
  assert.equal(details.status, 404)
  assert.equal(details.retryable, false)
  assert.equal(details.title, '没有找到这个页面')
  assert.equal(JSON.stringify(details).includes('private'), false)
})

test('router response permissions, rate limits and server errors have appropriate recovery', () => {
  for (const [status, retryable] of [[401, false], [403, false], [409, false], [429, true], [503, true]]) {
    const details = getRouteErrorDetails({ status, statusText: 'private', internal: false, data: 'private' })
    assert.equal(details.status, status)
    assert.equal(details.retryable, retryable)
    assert.equal(JSON.stringify(details).includes('private'), false)
  }
})

test('invalid router response status is normalized to a safe server error', () => {
  const details = getRouteErrorDetails({ status: 200, statusText: 'OK', internal: false, data: 'private' })
  assert.equal(details.status, 500)
  assert.equal(details.retryable, true)
})
