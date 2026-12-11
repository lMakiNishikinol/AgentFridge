import { NavLink } from 'react-router'
import { BookOpen, Camera, HeartPulse, Info, LogOut, MessageSquare, Refrigerator, Settings2 } from 'lucide-react'
import BrandMark from '@/shared/components/BrandMark/BrandMark'
import ThemeToggle from '@/shared/components/ThemeToggle/ThemeToggle'
import { useSessionActions } from '@/features/session/hooks/useSessionActions'
import { useReadiness } from '@/shared/hooks/useReadiness'
import { readinessLabel, readinessShortLabel } from '@/shared/api/readiness'
import { displayTime } from '@/shared/utils/businessTime'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import { resetPreviewConversations } from '@/features/chat/preview/previewChatGateway'
import { cn } from '@/shared/utils/cn'
import styles from './AppNavigation.module.css'

export default function AppNavigation() {
  const { logout } = useSessionActions()
  const readiness = useReadiness()
  const resetDraft = useChatDraftStore((state) => state.reset)
  const readinessDetail = [
    readinessLabel(readiness),
    'GET /readyz',
    readiness.code ? `错误码 ${readiness.code}` : '无错误码',
    readiness.checkedAt
      ? `检查时间 ${displayTime(readiness.checkedAt)}`
      : '尚未检查',
    readiness.status === 'ready' ? null : '点击重试',
  ]
    .filter((part): part is string => Boolean(part))
    .join(' · ')
  return (
    <aside className={styles.navigation} aria-label="应用导航">
      <NavLink
        to="/chat"
        onClick={() => resetDraft()}
        className={styles.brandLink}
        aria-label="AgentFridge，新对话"
      >
        <BrandMark compact />
      </NavLink>
      <nav className={styles.links} aria-label="主导航">
        <NavLink
          to="/chat"
          onClick={() => resetDraft()}
          className={({ isActive }) => cn(styles.navLink, isActive && styles.active)}
        >
          <MessageSquare size={21} />
          <span>对话</span>
        </NavLink>
        <NavLink
          to="/fridge"
          className={({ isActive }) => cn(styles.navLink, isActive && styles.active)}
        >
          <Refrigerator size={21} />
          <span>冰箱</span>
        </NavLink>
        <NavLink
          to="/recipes"
          className={({ isActive }) => cn(styles.navLink, isActive && styles.active)}
        >
          <BookOpen size={21} />
          <span>菜谱</span>
        </NavLink>
        <NavLink
          to="/food-events"
          className={({ isActive }) => cn(styles.navLink, isActive && styles.active)}
        >
          <Camera size={21} />
          <span>食材事件</span>
        </NavLink>
        <NavLink
          to="/profile"
          className={({ isActive }) => cn(styles.navLink, isActive && styles.active)}
        >
          <HeartPulse size={21} />
          <span>个人健康</span>
        </NavLink>
        <NavLink
          to="/settings/models"
          className={({ isActive }) => cn(styles.navLink, isActive && styles.active)}
        >
          <Settings2 size={21} />
          <span>模型设置</span>
        </NavLink>
        <NavLink
          to="/about"
          className={({ isActive }) => cn(styles.navLink, isActive && styles.active)}
        >
          <Info size={21} />
          <span>关于</span>
        </NavLink>
      </nav>
      <div className={styles.footer}>
        <button
          type="button"
          className={cn(
            styles.readiness,
            readiness.status === 'ready'
              ? styles.ready
              : readiness.status === 'not-ready'
                ? styles.notReady
                : styles.offline,
          )}
          onClick={() => {
            void readiness.retry()
          }}
          title={readinessDetail}
          aria-label={`全局就绪状态：${readinessDetail}`}
        >
          <span className={styles.readinessDot} aria-hidden="true" />
          <span className={styles.readinessText}>
            {readinessShortLabel(readiness)}
          </span>
        </button>
        <ThemeToggle />
        <span className={styles.householdDot} title="家庭共享空间" aria-label="家庭共享空间">
          AF
        </span>
        <button
          type="button"
          className={styles.logout}
          onClick={() => {
            resetPreviewConversations()
            logout.mutate()
          }}
          disabled={logout.isPending}
          aria-label="退出登录"
          title="退出登录"
        >
          <LogOut size={19} />
        </button>
        {logout.isError && (
          <span className={styles.error} role="alert">
            退出失败，请重试
          </span>
        )}
      </div>
    </aside>
  )
}
