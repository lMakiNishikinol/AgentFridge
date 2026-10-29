import { RefreshCw } from 'lucide-react'
import { useHealthProfile } from '@/features/profile/hooks/useHealthProfile'
import ProfileSection from '@/features/profile/components/ProfileSection/ProfileSection'
import HumanFigure from '@/features/profile/components/HumanFigure/HumanFigure'
import HealthNeeds from '@/features/profile/components/HealthNeeds/HealthNeeds'
import PageHeader from '@/shared/components/PageHeader/PageHeader'
import DataNotice from '@/shared/components/DataNotice/DataNotice'
import DataState from '@/shared/components/DataState/DataState'
import { Button } from '@/shared/components/ui/Button/Button'
import { cn } from '@/shared/utils/cn'
import styles from './ProfilePage.module.css'

export default function ProfilePage() {
  const { profile, preview, scenario, setScenario } = useHealthProfile()
  return (
    <main className={styles.page}>
      <title>个人健康 · AgentFridge</title>
      <PageHeader
        eyebrow="HEALTH PROFILE / 需求与依据"
        title="了解自己，从日常开始。"
        description="把目标、偏好与对话线索放在一起，也把不确定的信息说清楚。"
      >
        <Button
          variant="outline"
          size="sm"
          disabled={profile.isFetching}
          onClick={() => {
            void profile.refetch()
          }}
        >
          <RefreshCw size={14} />
          刷新
        </Button>
      </PageHeader>
      <DataNotice preview={preview}>
        {preview
          ? '人体与需求均用于界面演示；个性化目标为虚构示例，不是实际健康建议。'
          : '资料由当前家庭服务提供；读取失败时不会替换为默认资料。'}
      </DataNotice>
      {preview && (
        <div className={styles.scenarios} aria-label="健康演示场景">
          <span>审查演示状态</span>
          {(['default', 'personalized'] as const).map((entry) => (
            <button
              key={entry}
              type="button"
              aria-pressed={scenario === entry}
              className={cn(scenario === entry && styles.active)}
              onClick={() => setScenario(entry)}
            >
              {entry === 'default' ? '默认参考' : '个性化示例'}
            </button>
          ))}
        </div>
      )}
      <div className={styles.hero}>
        <HumanFigure defaultMode={profile.data?.mode === 'default' && !profile.isError} />
        <div className={styles.content}>
          {profile.isPending ? (
            <DataState kind="loading" title="正在读取健康资料…" />
          ) : profile.isError ? (
            <DataState
              kind="error"
              title="健康资料暂不可用"
              error={profile.error}
              onRetry={() => {
                void profile.refetch()
              }}
            />
          ) : (
            <HealthNeeds view={profile.data} />
          )}
        </div>
      </div>
      {profile.data && !profile.isError && (
        <>
          <div className={styles.sections}>
            <ProfileSection
              title="明确偏好"
              description="明确表达的设置，与推测分别保留。"
              kind="preferences"
              value={profile.data.explicit}
              loaded
            />
            <ProfileSection
              title="饮食限制"
              description="已有的明确限制优先，未提供不代表没有限制。"
              kind="restrictions"
              value={profile.data.restrictions}
              loaded
            />
          </div>
          <details className={styles.sources}>
            <summary>查看资料来源与版本</summary>
            {profile.data.sources.map((source, index) => (
              <p key={index}>{source}</p>
            ))}
            <p>
              {profile.data.version === null
                ? '默认参考 · 未加载真实画像版本'
                : `画像版本 ${profile.data.version}${preview ? '（演示）' : ''}`}
            </p>
          </details>
        </>
      )}
      <p className={styles.footnote}>
        当前页面展示后端授权范围内的资料，不通过 URL 指定用户。人体示意不代表某一位成员的诊断结果。
      </p>
    </main>
  )
}
