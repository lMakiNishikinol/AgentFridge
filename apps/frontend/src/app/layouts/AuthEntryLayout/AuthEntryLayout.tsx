import { Navigate, Outlet } from 'react-router'
import { Loader2 } from 'lucide-react'
import { useSession } from '@/features/session/hooks/useSession'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import styles from './AuthEntryLayout.module.css'

export default function AuthEntryLayout() {
  const { session, checking } = useSession()
  const resetDraft = useChatDraftStore((state) => state.reset)
  useEffect(() => {
    if (session.authenticated) resetDraft()
  }, [session.authenticated, resetDraft])
  if (checking)
    return (
      <main className={styles.loading} role="status">
        <Loader2 aria-hidden="true" />
        <p>正在连接家庭空间…</p>
      </main>
    )
  if (session.authenticated) return <Navigate to="/chat" replace />
  return <Outlet />
}
import { useEffect } from 'react'
