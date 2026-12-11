import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  readRecipeDetail,
  recipeListParams,
} from '../src/features/recipes/api/recipesProtocol.ts'
import { collectCursorPages } from '../src/features/recipes/api/paging.ts'
import { queryKeys } from '../src/shared/query/queryKeys.ts'
import {
  ApiResponseError,
  isNotFoundError,
} from '../src/shared/api/apiResponse.ts'
import {
  readinessFromResult,
  readinessLabel,
  readinessShortLabel,
  readyzPath,
} from '../src/shared/api/readiness.ts'

const envelope = (data) => ({ ok: true, request_id: 'req_recipe', data, error: null })
const failure = (code) => ({
  ok: false,
  request_id: 'req_recipe',
  data: null,
  error: { code, message: 'internal wording' },
})

const recipeItem = {
  id: 'recipe_1',
  name: '番茄炒蛋',
  status: 'accepted',
  created_at: '2026-12-01T01:00:00Z',
  updated_at: '2026-12-02T02:00:00Z',
  mode: '日常新做',
  duration: '15 分钟',
  photo_url: null,
  description: '说明',
  ingredients: ['番茄'],
  steps: ['炒'],
  nutrition: null,
  sources: ['来源'],
  version: 4,
}

test('recipe list params trim q, drop blank search and the all-status placeholder', () => {
  assert.deepEqual(recipeListParams({ q: '  番茄 ', status: 'accepted' }), {
    q: '番茄',
    status: 'accepted',
  })
  // Empty q must be omitted: the API rejects q shorter than one character.
  assert.deepEqual(recipeListParams({ q: '   ', status: 'all' }), {})
  assert.deepEqual(recipeListParams({ q: '汤', status: 'all' }), { q: '汤' })
  assert.deepEqual(recipeListParams({ q: '', status: 'eaten' }), { status: 'eaten' })
})

test('a filter change is a different query key, so paging restarts from cursor null', async () => {
  const firstName = queryKeys.recipeList('household', '番茄', 'all')
  assert.notDeepEqual(firstName, queryKeys.recipeList('household', '', 'all'))
  assert.notDeepEqual(firstName, queryKeys.recipeList('household', '番茄', 'prepared'))
  assert.deepEqual(
    queryKeys.recipeList('household', '番茄', 'all'),
    [...queryKeys.recipeListRoot('household'), '番茄', 'all'],
  )

  const calls = []
  const pages = new Map([
    [null, { items: ['a', 'b'], next_cursor: 'c1', recipes_version: 1 }],
    ['c1', { items: ['c'], next_cursor: null, recipes_version: 1 }],
  ])
  const fetchPage = async (cursor) => {
    calls.push(cursor)
    return pages.get(cursor)
  }
  assert.deepEqual(await collectCursorPages(fetchPage), ['a', 'b', 'c'])
  assert.deepEqual(calls, [null, 'c1'])

  // A new filter is a new walk: it must not resume the previous cursor.
  calls.length = 0
  assert.deepEqual(await collectCursorPages(fetchPage), ['a', 'b', 'c'])
  assert.deepEqual(calls, [null, 'c1'])
})

test('paging drops a mixed snapshot when the version changes mid-read', async () => {
  const fetchPage = async (cursor) =>
    cursor === null
      ? { items: ['a'], next_cursor: 'c1', recipes_version: 1 }
      : { items: ['b'], next_cursor: null, recipes_version: 2 }
  await assert.rejects(
    collectCursorPages(fetchPage),
    (error) => error instanceof ApiResponseError && error.code === 'VERSION_CONFLICT',
  )
})

test('recipe detail parses the newest payload and treats 404 as deleted', () => {
  const detail = readRecipeDetail(envelope(recipeItem))
  assert.equal(detail.id, 'recipe_1')
  assert.equal(detail.version, 4)
  assert.equal(detail.status, 'accepted')
  assert.equal(detail.createdAt, '2026-12-01T01:00:00Z')
  assert.equal(detail.photo, null)
  assert.equal(detail.nutrition, null)

  assert.throws(
    () => readRecipeDetail(failure('NOT_FOUND')),
    (error) => error instanceof ApiResponseError && error.code === 'NOT_FOUND',
  )
  assert.equal(isNotFoundError(new ApiResponseError('NOT_FOUND', 'req_recipe')), true)
  assert.equal(isNotFoundError({ isAxiosError: true, response: { status: 404 } }), true)
  assert.equal(isNotFoundError({ isAxiosError: true, response: { status: 500 } }), false)
  assert.throws(
    () => readRecipeDetail(envelope({ ...recipeItem, status: 'cooked' })),
  )
})

test('readiness maps ready, answered failures and no response to three states', () => {
  const checkedAt = '2026-12-10T08:00:00.000Z'
  const ready = readinessFromResult({
    status: 200,
    body: envelope({ status: 'ready', database: 'ok', cloud_runtime: 'disabled' }),
    checkedAt,
  })
  assert.deepEqual(ready, { status: 'ready', code: null, checkedAt })
  assert.equal(readinessLabel(ready), '就绪')
  assert.equal(readinessShortLabel(ready), '就绪')

  const notReady = readinessFromResult({
    status: 503,
    body: failure('UPSTREAM_UNAVAILABLE'),
    checkedAt,
  })
  assert.equal(notReady.status, 'not-ready')
  assert.equal(notReady.code, 'UPSTREAM_UNAVAILABLE')
  assert.equal(readinessLabel(notReady), '未就绪（数据库未升级或不可用）')
  assert.equal(readinessShortLabel(notReady), '未就绪')

  // A proxy may answer 503 with HTML; that is still "not ready", never "offline".
  const opaque = readinessFromResult({ status: 503, body: '<html>503</html>', checkedAt })
  assert.equal(opaque.status, 'not-ready')
  assert.equal(opaque.code, 'HTTP_503')

  const offline = readinessFromResult({ status: null, checkedAt })
  assert.equal(offline.status, 'offline')
  assert.equal(offline.code, 'NETWORK_ERROR')
  assert.equal(readinessLabel(offline), '离线')

  assert.equal(readyzPath('/api/v1'), '/readyz')
  assert.equal(readyzPath('http://host:8000/api/v1/'), 'http://host:8000/readyz')
})
