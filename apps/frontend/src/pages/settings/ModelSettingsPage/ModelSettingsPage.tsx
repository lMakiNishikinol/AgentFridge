import { useState } from 'react'
import { RefreshCw } from 'lucide-react'
import PageHeader from '@/shared/components/PageHeader/PageHeader'
import DataState from '@/shared/components/DataState/DataState'
import ModelSettingsForm from '@/features/settings/components/ModelSettingsForm/ModelSettingsForm'
import { Button } from '@/shared/components/ui/Button/Button'
import { useModelSettings } from '@/features/settings/hooks/useModelSettings'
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
        title="模型设置"
        description="分别配置聊天、识图和向量模型的 OpenAI 兼容 API。"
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
      {!usable ? (
        <section className={styles.blocked} role="status">
          <h2>当前会话不能修改模型设置</h2>
          <p>请使用真实账号登录后设置模型。</p>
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
