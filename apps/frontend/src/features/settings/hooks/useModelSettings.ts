import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import { http } from '@/shared/api/http'
import { queryKeys } from '@/shared/query/queryKeys'
import {
  getModelSettings,
  resetModelSettings,
  saveModelSettings,
} from '@/features/settings/api/modelSettingsClient'
import type {
  ModelSettingsData,
  ConnectionSettingsInput,
} from '@/features/settings/api/modelSettingsProtocol'

export function useModelSettings() {
  const { session } = useSession()
  // 开发演示登录没有真实家庭会话，不拿演示身份去打真实配置接口。
  const usable = session.authenticated && session.mode === 'api'
  const client = useQueryClient()
  const queryKey = queryKeys.modelSettings('household')
  const settings = useQuery({
    queryKey,
    queryFn: ({ signal }) => getModelSettings(http, signal),
    enabled: usable,
    retry: false,
    // 配置变化很少，避免窗口重新聚焦时把正在编辑的内容覆盖掉。
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  })
  const save = useMutation({
    gcTime: 0,
    mutationFn: (values: ConnectionSettingsInput) =>
      saveModelSettings(http, values),
    onSuccess: (data) => {
      if (data) client.setQueryData(queryKey, data)
    },
  })
  const reset = useMutation({
    mutationFn: () => resetModelSettings(http),
    onSuccess: (data) => {
      if (data) client.setQueryData(queryKey, data)
    },
  })
  // 写接口没回可解析的响应体时，重新读一次后端有效值作为唯一依据。
  const reloadIfUnread = async (result: ModelSettingsData | null) => {
    if (result === null) await settings.refetch()
  }
  return { settings, save, reset, usable, reloadIfUnread }
}
