import {
  modelSettingsPayload,
  readModelSettings,
  readOptionalModelSettings,
  type ModelSettingsData,
  type ModelSettingsInput,
} from './modelSettingsProtocol.ts'

/** 只需要 axios 实例的这一小部分能力；测试可注入记录型假客户端。 */
export interface ModelSettingsHttp {
  get: (path: string, config?: { signal?: AbortSignal }) => Promise<{ data: unknown }>
  put: (path: string, body: ModelSettingsInput) => Promise<{ data: unknown }>
  post: (path: string) => Promise<{ data: unknown }>
}

// baseURL 已含 /api/v1，这里只写资源路径。
const PATH = '/settings/models'

export async function getModelSettings(
  client: ModelSettingsHttp,
  signal?: AbortSignal,
): Promise<ModelSettingsData> {
  const response = await client.get(PATH, { signal })
  return readModelSettings(response.data)
}

export async function saveModelSettings(
  client: ModelSettingsHttp,
  input: ModelSettingsInput,
): Promise<ModelSettingsData | null> {
  const response = await client.put(PATH, modelSettingsPayload(input))
  return readOptionalModelSettings(response.data)
}

export async function resetModelSettings(
  client: ModelSettingsHttp,
): Promise<ModelSettingsData | null> {
  const response = await client.post(`${PATH}/reset`)
  return readOptionalModelSettings(response.data)
}
