import assert from 'node:assert/strict'
import { test } from 'node:test'
import { publicErrorMessage } from '../src/shared/api/apiResponse.ts'
import {
  SEND_FAILED_FALLBACK,
  TASK_RETRYABLE_MESSAGE,
  messageSendSchema,
  sendFailureMessage,
  sendReplyText,
  taskFailureMessage,
  taskReplyText,
} from '../src/features/chat/api/sendProtocol.ts'
import {
  TASK_NOT_FOUND_LIMIT,
  applyTaskStage,
  attachTaskId,
  buildThreadMessages,
  createPendingSend,
  degradeTaskPolling,
  elapsedSeconds,
  failPendingSend,
  pendingBubble,
  settlePendingSend,
  taskOutcome,
  visiblePending,
} from '../src/features/chat/utils/sendState.ts'
import {
  confirmBlockReason,
  experimentPath,
  issueTone,
  missingProfileVersion,
  proposalSchema,
  stateLabel,
} from '../src/features/proposals/api/proposalProtocol.ts'
import { resolveImageSrc } from '../src/shared/components/FoodImage/imageSrc.ts'

const conversation = (messages, overrides = {}) => ({
  id: 'abc12345',
  agent: 'main',
  title: '今晚吃什么',
  updatedAt: '2026-12-11T12:00:00+08:00',
  pinned: false,
  messages,
  backendThreadId: 'thread_1',
  version: 1,
  taskId: null,
  ...overrides,
})

const mealProposal = (overrides = {}) => ({
  kind: 'meal',
  result_ref: 'proposal_1',
  proposal_version: 3,
  payload_hash: 'hash_1',
  state: 'reviewed',
  review_status: 'passed',
  confirmable: true,
  confirmable_option_ids: ['opt_1'],
  option_issues: [
    {
      code: 'INGREDIENT_EXPIRED',
      message: '鸡蛋已过期',
      field: 'payload.options.0.ingredients',
      severity: 'hard',
    },
  ],
  hard_ok: true,
  expires_at: '2026-12-12T00:00:00+08:00',
  expected_versions: { inventory_version: 2, profile_version: null },
  sources: [],
  payload: {
    options: [
      {
        option_id: 'opt_1',
        title: '番茄炒蛋',
        mode: 'new',
        ingredients: [{ name: '番茄' }],
        steps: ['切番茄'],
      },
    ],
  },
  ...overrides,
})

test('提案与回合的错误码都有中文文案', () => {
  assert.equal(
    publicErrorMessage('PROPOSAL_REVIEW_BLOCKED'),
    '该提案未通过独立复核，不能确认。',
  )
  assert.equal(
    publicErrorMessage('INGREDIENT_EXPIRED'),
    '相关食材已过期，请刷新提案。',
  )
  assert.equal(
    publicErrorMessage('EXECUTION_CONFLICT'),
    '该回合已被消费或过期，请重新读取会话。',
  )
  assert.match(publicErrorMessage('INVALID_STATE'), /状态/)
  assert.match(publicErrorMessage('PROPOSAL_CONFLICT'), /提案/)
})

test('state=failed 读 error.code，缺 error 也给出可重试文案', () => {
  assert.equal(
    sendFailureMessage({
      state: 'failed',
      error: { code: 'INGREDIENT_EXPIRED', message: '已过期' },
    }),
    '相关食材已过期，请刷新提案。',
  )
  assert.equal(sendFailureMessage({ state: 'failed' }), SEND_FAILED_FALLBACK)
  assert.equal(sendFailureMessage({ state: 'succeeded', reply: '好的' }), null)
  assert.equal(
    sendReplyText({ state: 'needs_input', reply: null, missing_fields: ['用餐人数'] }),
    '还需要补充：用餐人数',
  )
})

test('profile_version=null 照常解析，但确认被阻断', () => {
  const parsed = proposalSchema.parse(mealProposal())
  assert.equal(parsed.expected_versions.profile_version, null)
  assert.equal(missingProfileVersion(parsed), true)
  assert.equal(confirmBlockReason(parsed), '缺少画像版本，需重新生成提案。')
  const ready = proposalSchema.parse(
    mealProposal({ expected_versions: { inventory_version: 2, profile_version: 7 } }),
  )
  assert.equal(missingProfileVersion(ready), false)
  assert.equal(confirmBlockReason(ready), null)
})

test('issues 读 code/severity 分色；复核未通过与拒绝文案分开', () => {
  const parsed = proposalSchema.parse(mealProposal())
  assert.equal(parsed.option_issues[0].code, 'INGREDIENT_EXPIRED')
  assert.equal(issueTone(parsed.option_issues[0].severity), 'hard')
  assert.equal(issueTone('warning'), 'warning')
  assert.equal(issueTone('missing'), 'warning')
  assert.equal(issueTone(undefined), 'warning')

  const blocked = proposalSchema.parse(
    mealProposal({
      state: 'rejected',
      review_status: 'blocked',
      confirmable: false,
      expected_versions: { inventory_version: 2, profile_version: 7 },
    }),
  )
  assert.equal(stateLabel(blocked.state, blocked.review_status), '复核未通过')
  assert.equal(confirmBlockReason(blocked), '复核未通过，不能确认。')

  assert.equal(
    experimentPath('proposal_1', 'opt_1'),
    '/recipes?experiment=proposal_1&option=opt_1',
  )
  assert.equal(experimentPath('proposal_1', null), '/recipes?experiment=proposal_1')
})

test('W08 异步受理：202 回执 state=queued 且首轮就带 task_id', () => {
  const accepted = {
    request_id: 'req_1',
    state: 'queued',
    reply: null,
    missing_fields: [],
    proposal: null,
    task_id: 'task_1',
    thread_id: 'abc12345',
    input_version: 4,
    messages: [],
  }
  const parsed = messageSendSchema.parse(accepted)
  assert.equal(parsed.state, 'queued')
  assert.equal(parsed.task_id, 'task_1')
  // 受理回执不是失败，也不立即结算：交给任务轮询。
  assert.equal(sendFailureMessage(parsed), null)
  assert.deepEqual(
    ['queued', 'running', 'waiting_user', 'retryable', 'succeeded', 'failed'].map(
      taskOutcome,
    ),
    ['polling', 'polling', 'waiting_user', 'failed', 'succeeded', 'failed'],
  )
})

test('retryable/failed 走错误态并可读重试文案', () => {
  assert.equal(taskFailureMessage('retryable', null), TASK_RETRYABLE_MESSAGE)
  assert.equal(
    taskFailureMessage('failed', { code: 'UPSTREAM_TIMEOUT' }),
    publicErrorMessage('UPSTREAM_TIMEOUT'),
  )
  assert.equal(taskFailureMessage('running', null), null)
  assert.equal(sendFailureMessage({ state: 'queued' }), null)
  assert.equal(
    taskReplyText({ reply: '', missing_fields: ['用餐人数'] }),
    '还需要补充：用餐人数',
  )
  assert.equal(taskReplyText({ reply: '来一份番茄炒蛋' }), '来一份番茄炒蛋')
  assert.equal(taskReplyText(null), null)
})

test('占位气泡：立即出现、阶段取真实任务状态、成功后让位给服务端消息', () => {
  const startedAt = 1_000_000
  let pending = createPendingSend({
    key: 'op1',
    text: '今晚吃什么',
    startedAt,
    conversationId: 'abc12345',
  })
  assert.equal(elapsedSeconds(pending, startedAt - 5_000), 0)
  assert.equal(pendingBubble(pending, startedAt).hint, '云端编排中，通常 10–60 秒。')

  const running = buildThreadMessages(conversation([]), pending, startedAt + 2_400)
  assert.deepEqual(
    running.map((message) => message.id),
    ['optimistic-user-op1', 'optimistic-assistant-op1'],
  )
  assert.equal(running[0].role, 'user')
  assert.equal(running[0].content, '今晚吃什么')
  assert.equal(running[1].pending.status, 'running')
  assert.equal(running[1].pending.stageLabel, null)
  assert.equal(running[1].pending.elapsedSeconds, 2)
  // 重复渲染不会重复插入乐观消息。
  assert.equal(buildThreadMessages(conversation([]), pending, startedAt).length, 2)

  pending = attachTaskId(pending, 'task_1')
  assert.equal(pending.taskId, 'task_1')
  pending = applyTaskStage(pending, 'queued')
  assert.equal(
    buildThreadMessages(null, pending, startedAt + 400)[1].pending.stageLabel,
    '正在排队',
  )

  pending = applyTaskStage(pending, 'running')
  assert.equal(
    buildThreadMessages(null, pending, startedAt)[1].pending.stageLabel,
    '正在处理',
  )
  assert.equal(applyTaskStage(pending, 'no-such-stage').stage, 'running')

  for (let miss = 1; miss <= TASK_NOT_FOUND_LIMIT; miss += 1) {
    pending = degradeTaskPolling(pending, miss)
  }
  const degraded = buildThreadMessages(null, pending, startedAt + 5_000)
  assert.equal(degraded[1].pending.degraded, true)
  assert.equal(degraded[1].pending.stageLabel, null)

  const server = conversation([
    {
      id: 'm1',
      role: 'user',
      content: '今晚吃什么',
      createdAt: new Date(startedAt).toISOString(),
    },
    {
      id: 'm2',
      role: 'assistant',
      content: '来一份番茄炒蛋',
      createdAt: new Date(startedAt + 9_000).toISOString(),
    },
  ])
  const settled = settlePendingSend(pending, '来一份番茄炒蛋')
  const done = buildThreadMessages(server, settled, startedAt + 9_200)
  assert.deepEqual(
    done.map((message) => message.id),
    ['m1', 'm2'],
  )
  assert.equal(done.some((message) => message.pending), false)
})

test('失败气泡停在同一占位 id 上并提供重试', () => {
  const startedAt = 2_000_000
  const failed = failPendingSend(
    createPendingSend({ key: 'op2', text: '再来一份', startedAt }),
    { code: 'EXECUTION_CONFLICT', message: '该回合已被消费或过期，请重新读取会话。' },
  )
  const messages = buildThreadMessages(null, failed, startedAt + 1_000)
  assert.equal(messages.length, 2)
  assert.equal(messages[1].id, 'optimistic-assistant-op2')
  assert.equal(messages[1].pending.status, 'failed')
  assert.equal(messages[1].pending.canRetry, true)
  assert.equal(
    messages[1].pending.errorMessage,
    '该回合已被消费或过期，请重新读取会话。',
  )
})

test('本轮气泡只在所属会话里显示（新对话 202 后跟随 createdId）', () => {
  const attached = createPendingSend({
    key: 'op3',
    text: '继续',
    startedAt: 0,
    conversationId: 'abc12345',
  })
  assert.equal(visiblePending(attached, 'abc12345', null), attached)
  assert.equal(visiblePending(attached, 'ffffffff', null), null)
  // 新对话页（尚无 createdId）里存在本轮气泡时，它就是刚发出的那一条，必须继续显示。
  assert.equal(visiblePending(attached, undefined, null), attached)
  // 新对话：202 后 createdId 就是当前会话，运行中的气泡必须继续显示。
  assert.equal(visiblePending(attached, undefined, 'abc12345'), attached)
  assert.equal(visiblePending(attached, 'abc12345', 'abc12345'), attached)

  const fresh = createPendingSend({ key: 'op4', text: '新对话', startedAt: 0 })
  // 没有会话 id 的旧状态只在还没有任何会话时显示。
  assert.equal(visiblePending(fresh, undefined, null), fresh)
  assert.equal(visiblePending(fresh, undefined, 'abc12345'), null)
  assert.equal(visiblePending(fresh, 'abc12345', null), null)
  assert.equal(visiblePending(null, 'abc12345', null), null)
})

test('图片的相对 /api 路径补服务根，绝对地址与 data: 不动', () => {
  assert.equal(
    resolveImageSrc('/api/lots/lot_1/photo', 'https://fridge.example.com/api/v1'),
    'https://fridge.example.com/api/lots/lot_1/photo',
  )
  assert.equal(resolveImageSrc('/api/lots/lot_1/photo', '/api/v1'), '/api/lots/lot_1/photo')
  assert.equal(
    resolveImageSrc('/api/v1/lots/lot_1/photo', 'https://fridge.example.com/api/v1/'),
    'https://fridge.example.com/api/v1/lots/lot_1/photo',
  )
  assert.equal(
    resolveImageSrc('https://cdn.example.com/a.png', 'https://fridge.example.com/api/v1'),
    'https://cdn.example.com/a.png',
  )
  assert.equal(
    resolveImageSrc('data:image/png;base64,AAAA', 'https://fridge.example.com/api/v1'),
    'data:image/png;base64,AAAA',
  )
  assert.equal(resolveImageSrc('photos/a.png', '/api/v1'), 'photos/a.png')
  assert.equal(resolveImageSrc(null), null)
})
