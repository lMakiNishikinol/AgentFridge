import { NavLink } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, Database, RefreshCw } from 'lucide-react'
import { getProfile } from '@/features/profile/api/profileApi'
import ProfileSection from '@/features/profile/components/ProfileSection/ProfileSection'
import { useSession } from '@/features/session/hooks/useSession'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import { queryKeys } from '@/shared/query/queryKeys'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './ProfilePage.module.css'

export default function ProfilePage() {
  const { session } = useSession()
  const resetDraft = useChatDraftStore((state) => state.reset)
  const preview = session.mode === 'preview'
  const profile = useQuery({
    queryKey: queryKeys.profile('household'),
    queryFn: ({ signal }) => getProfile(signal),
    enabled: !preview,
    retry: false,
  })
  const loaded = Boolean(profile.data)
  return (
    <main className={styles.page}>
      <title>健康画像 · AgentFridge</title>
      <header className={styles.header}>
        <div>
          <p className={styles.eyebrow}>属于这个家庭的饮食记忆</p>
          <h1>健康画像</h1>
          <p>了解偏好，记住限制。让每一次选择，都更贴合日常。</p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={preview || profile.isFetching}
          onClick={() => {
            void profile.refetch()
          }}
        >
          <RefreshCw size={14} />
          刷新
        </Button>
      </header>
      {preview && (
        <div className={styles.notice}>
          <Database size={18} />
          <span>
            尚未连接家庭健康资料
            <small>这里仅展示页面结构，所有画像内容将在连接后从家庭服务读取。</small>
          </span>
        </div>
      )}
      {!preview && profile.isPending && (
        <div className={styles.notice} role="status">
          正在读取家庭健康资料…
        </div>
      )}
      {profile.isError && (
        <div className={styles.error} role="alert">
          {requestErrorMessage(profile.error)} 你可以使用上方按钮重新读取。
        </div>
      )}
      <div className={styles.grid}>
        <ProfileSection
          title="明确偏好"
          description="由家庭成员明确表达的口味与饮食习惯。"
          kind="preferences"
          value={profile.data?.explicit_preferences}
          loaded={loaded}
        />
        <ProfileSection
          title="饮食限制"
          description="需要认真对待的排除食材与饮食约束。"
          kind="restrictions"
          value={profile.data?.restrictions}
          loaded={loaded}
        />
        <ProfileSection
          title="健康目标"
          description="仅展示已记录的目标，不自动填入参考值。"
          kind="targets"
          value={profile.data?.targets}
          loaded={loaded}
        />
        <ProfileSection
          title="推断与待确认信息"
          description="与明确偏好分开保留，方便后续核对来源。"
          kind="inferred"
          value={profile.data?.inferred}
          loaded={loaded}
        />
      </div>
      <footer className={styles.footer}>
        <div>
          <h2>有新的偏好想告诉我们？</h2>
          <p>和健康助手聊一聊，再审阅需要确认的修改。</p>
        </div>
        <Button asChild variant="outline">
          <NavLink to="/chat" onClick={() => resetDraft('health')}>
            与健康助手聊聊 <ArrowUpRight size={15} />
          </NavLink>
        </Button>
      </footer>
      <p className={styles.version}>
        {loaded
          ? `画像版本 ${profile.data?.profile_version} · 数据来自当前家庭服务`
          : '家庭健康资料 · 尚未获取数据'}
      </p>
    </main>
  )
}
