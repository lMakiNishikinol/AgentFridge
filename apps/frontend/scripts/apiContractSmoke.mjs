// End-to-end contract smoke for the browser adapters: it calls the real FastAPI
// service with the exact payloads the feature adapters build, then maps the
// responses through the same Zod protocol modules the pages use.
//
// Usage (backend must be running against an isolated database):
//   node --experimental-strip-types scripts/apiContractSmoke.mjs
// Environment:
//   AF_SMOKE_BASE_URL   default http://127.0.0.1:8011/api/v1
//   AF_SMOKE_ORIGIN     must match AF_ALLOWED_ORIGINS of the running backend
//   AF_SMOKE_ACCOUNT    seeded local test account
//   AF_SMOKE_PASSWORD   its password
import assert from 'node:assert/strict'
import process from 'node:process'
import { businessDate } from '../src/shared/utils/businessTime.ts'
import {
  lotCorrectionPayload,
  readInventory,
  readLotCorrection,
} from '../src/features/fridge/api/inventoryProtocol.ts'
import {
  intakePayload,
  readIntakePage,
  readIntakeSummary,
  readRecipeDetail,
  readRecipePage,
  readRecordedIntake,
  toIntake,
  toRecipe,
} from '../src/features/recipes/api/recipesProtocol.ts'
import {
  readConversationData,
  readConversationPage,
  readConversationSummary,
} from '../src/features/chat/api/historyProtocol.ts'
import { readTaskResponse } from '../src/features/tasks/api/taskProtocol.ts'
import { readProfile } from '../src/features/profile/api/profileProtocol.ts'

const base = process.env.AF_SMOKE_BASE_URL ?? 'http://127.0.0.1:8011/api/v1'
const origin = process.env.AF_SMOKE_ORIGIN ?? 'http://localhost:5173'
const account = process.env.AF_SMOKE_ACCOUNT
const password = process.env.AF_SMOKE_PASSWORD
if (!account || !password) throw new Error('AF_SMOKE_ACCOUNT/AF_SMOKE_PASSWORD are required')

const results = []
let cookie = ''
let csrf = ''

function record(name, detail) {
  results.push(`${name}: ${detail}`)
  console.log(`ok   ${name}${detail ? ` — ${detail}` : ''}`)
}

async function call(method, path, { json, form, key } = {}) {
  const headers = { Origin: origin }
  if (cookie) headers.Cookie = cookie
  if (csrf && method !== 'GET') headers['X-CSRF-Token'] = csrf
  if (key) headers['Idempotency-Key'] = key
  if (json !== undefined) headers['Content-Type'] = 'application/json'
  const response = await fetch(`${base}${path}`, {
    method,
    headers,
    body: json !== undefined ? JSON.stringify(json) : form,
  })
  const setCookies = response.headers.getSetCookie?.() ?? []
  if (setCookies.length) cookie = setCookies.map((value) => value.split(';')[0]).join('; ')
  const text = await response.text()
  const body = text ? JSON.parse(text) : null
  return { status: response.status, body, headers: response.headers }
}

function expectOk(response, status = 200) {
  assert.equal(response.status, status, JSON.stringify(response.body))
  assert.equal(response.body.ok, true)
  assert.equal(response.body.error, null)
  return response.body
}

const login = await call('POST', '/session', { json: { account, password } })
const session = expectOk(login, 201)
csrf = session.data.csrf_token
assert.match(session.request_id, /^req_/)
record('登录', `household=${session.data.household.name}`)

const sessionRead = expectOk(await call('GET', '/session'))
assert.equal(sessionRead.data.csrf_token, csrf)
record('会话读取', 'csrf 与登录一致')

const inventory = readInventory(expectOk(await call('GET', '/inventory?limit=20')))
record('库存读取', `${inventory.items.length} 项 · version=${inventory.version}`)

const target = inventory.items[0]
if (target) {
  const note = `接口联调检查 ${new Date().toISOString()}`
  const patch = {
    id: target.id,
    expectedVersion: target.version,
    name: target.name,
    category: target.category,
    quantity: target.quantity ?? '',
    unit: target.unit ?? '',
    purchasedAt: target.purchasedAt ?? '',
    cookedAt: target.cookedAt ? businessDate(target.cookedAt) : '',
    openedAt: target.openedAt ? businessDate(target.openedAt) : '',
    note,
    energy: '',
    basis: '',
    photos: [],
    baseline: target,
  }
  const payload = lotCorrectionPayload(patch)
  const corrected = readLotCorrection(
    expectOk(await call('POST', `/inventory/${encodeURIComponent(target.id)}/corrections`, {
      json: payload,
      key: crypto.randomUUID(),
    })),
  )
  assert.equal(corrected.item.note, note)
  assert.equal(corrected.item.version, target.version + 1)
  // Unchanged date facts were omitted, so exact instants survive the correction.
  assert.equal(corrected.item.cookedAt, target.cookedAt)
  assert.equal(corrected.item.purchasedAt, target.purchasedAt)
  assert.ok(corrected.inventoryVersion > inventory.version - 1)
  record('批次文字修正', `version ${target.version} → ${corrected.item.version}，精确时刻保留`)

  const png = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
    'base64',
  )
  const form = new FormData()
  form.append(
    'metadata',
    JSON.stringify(
      lotCorrectionPayload({
        ...patch,
        expectedVersion: corrected.item.version,
        note: corrected.item.note,
        baseline: corrected.item,
      }),
    ),
  )
  form.append('files', new Blob([png], { type: 'image/png' }), 'smoke.png')
  const photographed = readLotCorrection(
    expectOk(await call('POST', `/inventory/${encodeURIComponent(target.id)}/corrections/photos`, {
      form,
      key: crypto.randomUUID(),
    })),
  )
  assert.ok(photographed.item.photo)
  const media = await fetch(new URL(photographed.item.photo, base), { headers: { Cookie: cookie } })
  assert.equal(media.status, 200)
  assert.equal(media.headers.get('content-type'), 'image/png')
  record('批次照片证据', `photo=${photographed.item.photo}`)
} else {
  record('批次修正', '跳过（测试库没有库存批次）')
}

const filtered = readInventory(expectOk(await call('GET', '/inventory?category=fresh&limit=20')))
assert.ok(filtered.items.every((item) => item.category === 'fresh'))
const searchName = inventory.items[0]?.name
if (searchName) {
  const searched = readInventory(
    expectOk(await call('GET', `/inventory?q=${encodeURIComponent(searchName)}&limit=20`)),
  )
  assert.ok(searched.items.some((item) => item.name === searchName))
}
record('库存服务端筛选', `fresh=${filtered.items.length} · 名称搜索=${searchName ? '有结果' : '空库存'}`)

// Mirror the adapter's paging loop for recipe history.
async function readAllRecipes() {
  const items = []
  let cursor = null
  let version = null
  for (let page = 0; page < 5; page += 1) {
    const query = `/recipes?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`
    const data = readRecipePage(expectOk(await call('GET', query)))
    version ??= data.recipes_version
    items.push(...data.items)
    cursor = data.next_cursor
    if (!cursor) break
  }
  return { items, version }
}

const recipeHistory = await readAllRecipes()
const recipes = recipeHistory.items.map(toRecipe)
if (recipes.length <= 100)
  throw new Error(`fixture expected more than one recipe page, saw ${recipes.length}`)
if (recipes.length) {
  const detail = readRecipeDetail(
    expectOk(await call('GET', `/recipes/${encodeURIComponent(recipes[0].id)}`)),
  )
  assert.equal(detail.id, recipes[0].id)
  assert.equal(detail.name, recipes[0].name)
  assert.ok(Array.isArray(detail.steps))
}
record('菜谱历史', `${recipes.length} 条（多页合并）· recipes_version=${recipeHistory.version}`)

const recipeExport = await call('GET', '/recipes/export?limit=100')
assert.equal(recipeExport.status, 200, JSON.stringify(recipeExport.body))
assert.ok(
  recipeExport.headers.get('content-disposition')?.includes('attachment'),
  'export must be a download',
)
const exported = readRecipePage(recipeExport.body)
assert.equal(exported.items.length, Math.min(recipes.length, 100))
record('菜谱导出', `${exported.items.length} 条 · 带下载头`)

const today = businessDate()
const start = businessDate(new Date(Date.now() - 92 * 86_400_000))

// Mirror the adapter's paging loop: follow next_cursor, never assume one page.
async function readAllIntakes() {
  const items = []
  let cursor = null
  for (let page = 0; page < 5; page += 1) {
    const query = `/intakes?start=${start}&end=${today}&limit=100${
      cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''
    }`
    const data = readIntakePage(expectOk(await call('GET', query)))
    items.push(...data.items)
    cursor = data.next_cursor
    if (!cursor) break
  }
  return items
}

const initialIntakes = await readAllIntakes()
record('摄入列表', `${initialIntakes.length} 条 · ${start} ~ ${today}`)

const intakeBody = intakePayload({
  recipeId: recipes[0]?.id ?? null,
  name: `联调检查饮食 ${today}`,
  date: today,
  portion: '联调检查份量',
  energy: '123.45',
  protein: '',
  fat: '',
  carbs: '',
  sodium: '0',
})
const key = crypto.randomUUID()
const recorded = readRecordedIntake(expectOk(await call('POST', '/intakes', { json: intakeBody, key })))
assert.equal(recorded.name, intakeBody.name)
assert.equal(recorded.date, today)
assert.equal(recorded.nutrition.energy, '123.45')
assert.equal(recorded.nutrition.protein, null)
assert.equal(recorded.nutrition.basis, '本次实际食用：联调检查份量')
const replay = readRecordedIntake(expectOk(await call('POST', '/intakes', { json: intakeBody, key })))
assert.equal(replay.id, recorded.id, '同一幂等键必须重放原结果')
record('记录摄入 + 幂等重放', `intake=${recorded.id}`)

const listAfter = await readAllIntakes()
assert.ok(listAfter.some((item) => item.id === recorded.id))
assert.equal(toIntake(listAfter.find((item) => item.id === recorded.id)).origin, recorded.origin)
if (listAfter.length <= 100)
  throw new Error(`fixture expected more than one intake page, saw ${listAfter.length}`)
record('摄入回读', `${listAfter.length} 条（多页合并）`)

const summary = readIntakeSummary(
  expectOk(await call('GET', `/intakes/summary?start=${start}&end=${today}`)),
)
assert.equal(summary.count, listAfter.length)
assert.ok(summary.missingEnergy >= 0 && summary.missingEnergy <= summary.count)
record('摄入汇总', `${summary.count} 条 · 能量缺失 ${summary.missingEnergy} 条`)

const profile = readProfile(expectOk(await call('GET', '/profile')))
assert.ok(['default', 'personalized'].includes(profile.mode))
assert.equal(profile.scope, 'household')
assert.ok(Array.isArray(profile.default_reference.needs))
record('家庭画像', `mode=${profile.mode} · version=${profile.profile_version}`)

// Mirror the adapter's paging loops for conversations and messages.
async function readAllConversations() {
  const items = []
  let cursor = null
  for (let page = 0; page < 5; page += 1) {
    const query = `/chat/conversations?agent=main&limit=100${
      cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''
    }`
    const data = readConversationPage(expectOk(await call('GET', query)))
    items.push(...data.items)
    cursor = data.next_cursor
    if (!cursor) break
  }
  return items
}

async function readConversationDetail(routeId) {
  const messages = []
  let summary = null
  let cursor = null
  for (let page = 0; page < 5; page += 1) {
    const query = `/chat/conversations/main/${routeId}?limit=100${
      cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''
    }`
    const data = readConversationData(expectOk(await call('GET', query)))
    summary ??= data
    messages.push(...data.messages)
    cursor = data.next_cursor
    if (!cursor) break
  }
  return { summary, messages }
}

const conversations = await readAllConversations()
if (conversations.length) {
  if (conversations.length <= 100)
    throw new Error(`fixture expected more than one conversation page, saw ${conversations.length}`)
  const searched = readConversationPage(
    expectOk(
      await call(
        'GET',
        `/chat/conversations?agent=main&limit=100&q=${encodeURIComponent('多页')}`,
      ),
    ),
  )
  assert.ok(searched.items.length >= 1)
  assert.ok(searched.items.every((entry) => entry.title.includes('多页')))
  const health = readConversationPage(
    expectOk(await call('GET', '/chat/conversations?agent=health&limit=100')),
  )
  assert.equal(health.items.length, 0, 'the page never writes the health namespace')
  const head = conversations.find((entry) => entry.title === '联调检查历史对话') ?? conversations[0]
  const detail = await readConversationDetail(head.id)
  assert.equal(detail.summary.id, head.id)
  assert.ok(detail.messages.length >= 1)
  const headMessages = detail.messages.length
  const pinPath = `/chat/conversations/main/${head.id}/pin`
  const pinBody = { expected_version: head.version, pinned: !head.pinned }
  const pinKey = crypto.randomUUID()
  const pinned = readConversationSummary(
    expectOk(await call('POST', pinPath, { json: pinBody, key: pinKey })),
  )
  assert.equal(pinned.pinned, !head.pinned)
  assert.equal(pinned.version, head.version + 1)
  const replayed = readConversationSummary(
    expectOk(await call('POST', pinPath, { json: pinBody, key: pinKey })),
  )
  assert.deepEqual(replayed, pinned)
  // Restore the previous state so repeated runs start from the same place.
  const restored = readConversationSummary(
    expectOk(
      await call('POST', pinPath, {
        json: { expected_version: pinned.version, pinned: head.pinned },
        key: crypto.randomUUID(),
      }),
    ),
  )
  assert.equal(restored.pinned, head.pinned)
  let taskNote = ''
  if (detail.summary.task_id) {
    const taskBody = expectOk(await call('GET', `/tasks/${detail.summary.task_id}`))
    const task = readTaskResponse(taskBody)
    assert.equal(task.data.request_id, 'req_smoke_fixture')
    assert.equal(task.queryRequestId, taskBody.request_id)
    assert.notEqual(task.data.request_id, task.queryRequestId)
    assert.equal(task.data.state, 'succeeded')
    assert.equal(task.data.result.reply, '联调检查任务已完成')
    taskNote = ` · 任务 ${task.data.state}`
  }
  let multiNote = ''
  const multi = conversations.find((entry) => entry.title === '联调多页会话')
  if (multi) {
    const full = await readConversationDetail(multi.id)
    assert.equal(full.messages.length, 120)
    assert.equal(full.messages[0].content, '多页消息 000')
    assert.equal(full.messages[119].content, '多页消息 119')
    multiNote = ' · 120 条消息跨页合并'
  }
  record(
    '聊天历史读取 + 置顶',
    `${conversations.length} 段（多页）· 首段 ${headMessages} 条消息 · version ${head.version}→${restored.version}${taskNote}${multiNote}`,
  )
} else {
  record('聊天历史读取', '空历史（尚无会话）')
}

console.log(`\n${results.length} checks passed against ${base}`)
