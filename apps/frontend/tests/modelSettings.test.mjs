import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  ModelSettingsError,
  modelSettingsErrorMessage,
  modelSettingsPayload,
  readModelSettings,
} from '../src/features/settings/api/modelSettingsProtocol.ts'
import {
  getModelSettings,
  resetModelSettings,
  saveModelSettings,
} from '../src/features/settings/api/modelSettingsClient.ts'
import {
  EMBEDDING_REBUILD_WARNING,
  beginResetConfirm,
  closeResetConfirm,
  closedResetConfirm,
  defaultText,
  formFieldErrors,
  formSyncKey,
  isFieldOverridden,
  isFormDirty,
  modelSettingsFormSchema,
  modelSettingsView,
  openResetConfirm,
  settleResetConfirm,
  toFormValues,
} from '../src/features/settings/utils/modelSettingsView.ts'

// 语雀式响应包：契约示例只画了 ok + data，backend 真实响应还会带 request_id / error。
const envelope = (data) => ({ ok: true, request_id: 'req_model', data, error: null })

const backendData = {
  effective: {
    vision_model: 'qwen-vl-max',
    chat_model: 'deepseek-chat',
    embedding_model: 'text-embedding-v4',
  },
  defaults: {
    vision_model: 'qwen-vl-max',
    chat_model: 'deepseek-chat',
    embedding_model: 'text-embedding-v3',
  },
  overridden: true,
  updated_at: '2026-11-22T02:00:00Z',
}

const input = {
  vision_model: 'qwen-vl-max',
  chat_model: 'deepseek-chat',
  embedding_model: 'text-embedding-v4',
}

/** 记录调用参数的假 axios：用于断言方法与请求体。 */
function recordingClient(responseBody = envelope(backendData)) {
  const calls = []
  return {
    calls,
    get: async (path) => {
      calls.push(['GET', path])
      return { data: responseBody }
    },
    put: async (path, body) => {
      calls.push(['PUT', path, body])
      return { data: envelope({ ...backendData, effective: body }) }
    },
    post: async (path) => {
      calls.push(['POST', path])
      return { data: envelope({ ...backendData, overridden: false }) }
    },
  }
}

test('① 初始值来自后端 effective，默认值只作说明并标出已自定义', () => {
  const view = modelSettingsView(readModelSettings(envelope(backendData)))
  assert.deepEqual(
    view.fields.map((field) => [field.label, field.value, field.defaultText]),
    [
      ['识图模型', 'qwen-vl-max', '默认值：qwen-vl-max'],
      ['聊天模型', 'deepseek-chat', '默认值：deepseek-chat'],
      // 输入框拿到的是生效值，不是默认值。
      ['向量模型', 'text-embedding-v4', '默认值：text-embedding-v3'],
    ],
  )
  assert.equal(view.fields[0].overridden, false)
  assert.equal(view.fields[2].overridden, true)
  assert.equal(view.statusText, '已自定义')
  assert.match(view.updatedText, /^最近更新：/)
  // 契约示例（无 request_id / error）同样可读。
  assert.equal(readModelSettings({ ok: true, data: backendData }).effective.embedding_model,
    'text-embedding-v4')
  assert.equal(defaultText('  '), '默认值：后端未配置')
  assert.equal(
    isFieldOverridden(input, backendData.defaults, 'embedding_model'),
    true,
  )
  // 向量模型必须带"重建索引"警告，其余字段不制造噪音。
  assert.equal(view.fields[2].warning, EMBEDDING_REBUILD_WARNING)
  assert.match(view.fields[2].warning, /会导致已有向量索引失效/)
  assert.match(view.fields[2].warning, /重建索引/)
  assert.match(view.fields[2].warning, /不会立即生效/)
  assert.equal(view.fields[0].warning, null)
  assert.equal(view.fields[1].warning, null)
  // 表单重建 key：后端有效值或更新时间未变时不打断输入。
  assert.equal(formSyncKey(readModelSettings(envelope(backendData))),
    formSyncKey(readModelSettings({ ok: true, data: backendData })))
  assert.notEqual(
    formSyncKey(readModelSettings(envelope(backendData))),
    formSyncKey({ ...backendData, effective: { ...backendData.effective, chat_model: 'other' } }),
  )
  // 契约形状不符时不能猜，直接报错。
  assert.throws(() => readModelSettings({ ok: true, data: { effective: {} } }))
})

test('② 保存只提交三个字段且调用 PUT /settings/models', async () => {
  const client = recordingClient()
  const saved = await saveModelSettings(client, {
    vision_model: '  qwen-vl-max  ',
    chat_model: ' deepseek-chat ',
    embedding_model: 'text-embedding-v4 ',
  })
  assert.equal(client.calls.length, 1)
  const [method, path, body] = client.calls[0]
  assert.equal(method, 'PUT')
  assert.equal(path, '/settings/models')
  assert.deepEqual(body, input)
  assert.deepEqual(Object.keys(body), ['vision_model', 'chat_model', 'embedding_model'])
  assert.deepEqual(body, modelSettingsPayload(body))
  // 写入成功后用响应体回填，不依赖本地猜测。
  assert.deepEqual(saved.effective, input)
  await getModelSettings(client)
  assert.deepEqual(client.calls.at(-1), ['GET', '/settings/models'])
  // 写接口没回可解析响应体时返回 null，由调用方重新 GET。
  const quiet = { ...recordingClient(), put: async () => ({ data: { ok: true } }) }
  assert.equal(await saveModelSettings(quiet, input), null)
})

test('③ 后端拒绝时原样展示后端文案，不吞错', async () => {
  const failure = {
    ok: false,
    request_id: 'req_err',
    data: null,
    error: { code: 'VALIDATION_ERROR', message: 'embedding_model 不在可用模型列表中' },
  }
  const axiosError = { isAxiosError: true, response: { status: 422, data: failure } }
  const failing = {
    ...recordingClient(),
    put: async () => {
      throw axiosError
    },
  }
  await assert.rejects(saveModelSettings(failing, input), (error) => {
    assert.equal(modelSettingsErrorMessage(error), 'embedding_model 不在可用模型列表中')
    return true
  })
  // 2xx 但 ok:false 的响应体也要保留后端文案。
  assert.throws(() => readModelSettings(failure), (error) => {
    assert.ok(error instanceof ModelSettingsError)
    assert.equal(error.code, 'VALIDATION_ERROR')
    assert.equal(modelSettingsErrorMessage(error), 'embedding_model 不在可用模型列表中')
    return true
  })
  assert.equal(
    modelSettingsErrorMessage(new ModelSettingsError('INTERNAL_ERROR', 'req', '')),
    '服务暂时无法处理这一步，请稍后重试。',
  )
  // 没有后端文案时才回落到项目统一映射。
  assert.equal(
    modelSettingsErrorMessage({ isAxiosError: true, response: { status: 503 } }),
    '家庭服务暂时不可用，请稍后重试。',
  )
  assert.equal(modelSettingsErrorMessage(new Error('raw internals')), '暂时无法读取内容，请稍后重试。')
})

test('④ 恢复默认必须先二次确认，确认中不允许重复提交', async () => {
  const client = recordingClient()
  let requests = 0
  const guarded = {
    ...client,
    post: async (path) => {
      requests += 1
      return client.post(path)
    },
  }
  // 与页面一致：只有状态机能给出"确认中"时才真正发起 reset。
  const confirmReset = async (state) => {
    const next = beginResetConfirm(state)
    if (!next) return null
    return resetModelSettings(guarded)
  }

  // 未点击"恢复默认"时，不会发出任何请求。
  assert.equal(await confirmReset(closedResetConfirm), null)
  assert.equal(requests, 0)

  const opened = openResetConfirm()
  assert.equal(opened.open, true)
  const restored = await confirmReset(opened)
  assert.equal(requests, 1)
  assert.deepEqual(client.calls.at(-1), ['POST', '/settings/models/reset'])
  assert.equal(restored.overridden, false)

  // 提交中再次点击被挡住，不会重复 reset。
  const pending = beginResetConfirm(opened)
  assert.deepEqual(pending, { open: true, pending: true })
  assert.equal(beginResetConfirm(pending), null)
  assert.equal(requests, 1)

  // 失败保留对话框可重试；成功后关闭。
  assert.deepEqual(settleResetConfirm(pending, false), { open: true, pending: false })
  assert.deepEqual(settleResetConfirm(pending, true), closedResetConfirm)
  assert.deepEqual(closeResetConfirm(), closedResetConfirm)
})

test('表单校验：空值不等于恢复默认，未改动时不允许保存', () => {
  assert.equal(modelSettingsFormSchema.safeParse({ ...input, chat_model: '   ' }).success, false)
  assert.deepEqual(formFieldErrors({ ...input, chat_model: '' }), {
    chat_model: '请填写聊天模型名称',
  })
  assert.deepEqual(formFieldErrors(input), {})
  assert.deepEqual(modelSettingsFormSchema.parse({ ...input, vision_model: ' qwen ' }).vision_model,
    'qwen')
  assert.equal(isFormDirty(toFormValues(input), input), false)
  assert.equal(isFormDirty({ ...input, chat_model: 'other' }, input), true)
  assert.equal(isFormDirty({ ...input, chat_model: ' deepseek-chat ' }, input), false)
})


test('connection updates can save one capability without submitting the other model names', async () => {
  let body
  const client = { put: async (path, input) => { assert.equal(path, '/settings/models'); body = input; return { data: { ok: true } } } }
  await saveModelSettings(client, { chat_model: ' custom-chat ', connections: { chat: { base_url: 'https://provider.example/v1', api_key: 'fixture' } } })
  assert.equal(body.chat_model, 'custom-chat')
  assert.equal(body.connections.chat.api_key, 'fixture')
  assert.equal(Object.hasOwn(body, 'vision_model'), false)
  assert.equal(Object.hasOwn(body, 'embedding_model'), false)
})
