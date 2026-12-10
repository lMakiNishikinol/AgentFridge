import { useState } from 'react'
import { RefreshCw } from 'lucide-react'
import PageHeader from '@/shared/components/PageHeader/PageHeader'
import DataNotice from '@/shared/components/DataNotice/DataNotice'
import DataState from '@/shared/components/DataState/DataState'
import ModelSettingsForm from '@/features/settings/components/ModelSettingsForm/ModelSettingsForm'
import { Button } from '@/shared/components/ui/Button/Button'
import { useModelSettings } from '@/features/settings/hooks/useModelSettings'
import { formSyncKey } from '@/features/settings/utils/modelSettingsView'
import styles from './ModelSettingsPage.module.css'

export default function ModelSettingsPage() {
  const { settings, save, reset, usable, reloadIfUnread } = useModelSettings()
  const [notice, setNotice] = useState('')
  const data = settings.data
  const busy = save.isPending || reset.isPending

  return (
    <main className={styles.page}>
      <title>模型设置 · AgentFridge</title>
      <PageHeader
        eyebrow="MODEL SETTINGS / 模型与索引"
        title="模型，交给这里管理。"
        description="识图、聊天与向量模型的有效值由后端决定：未自定义时使用 .env 默认值，自定义后会覆盖默认值。"
      >
        <Button
          variant="outline"
          size="sm"
          disabled={!usable || busy || settings.isFetching}
          onClick={() => {
            setNotice('')
            void settings.refetch()
          }}
        >
          <RefreshCw size={14} />
          重新读取
        </Button>
      </PageHeader>
      <DataNotice preview={!usable}>
        {usable
          ? '页面只展示后端返回的有效值与默认值，不在浏览器里自行推导回退规则。'
          : '开发演示登录不读取真实配置；用真实家庭账号登录后才能编辑模型设置。'}
      </DataNotice>

      {!usable ? (
        <section className={styles.blocked} role="status">
          <h2>当前会话不能修改模型设置</h2>
          <p>
            模型设置属于后端运行配置，开发演示登录没有真实家庭会话。请退出演示并使用真实账号登录后再打开本页。
          </p>
        </section>
      ) : settings.isPending ? (
        <DataState kind="loading" title="正在读取模型设置…" />
      ) : settings.isError ? (
        <DataState
          kind="error"
          title="模型设置暂不可用"
          error={settings.error}
          onRetry={() => {
            void settings.refetch()
          }}
        />
      ) : data ? (
        <ModelSettingsForm
          // 后端有效值变化时重建表单：初始值始终等于后端 effective。
          key={formSyncKey(data)}
          data={data}
          saving={save.isPending}
          resetting={reset.isPending}
          notice={notice}
          onNotice={setNotice}
          onSave={(values) => save.mutateAsync(values)}
          onReset={() => reset.mutateAsync()}
          onReload={reloadIfUnread}
        />
      ) : null}
    </main>
  )
}
