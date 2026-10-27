import { Navigate, Outlet } from 'react-router'
import { useSession } from '@/features/session/hooks/useSession'
import styles from './ProtectedLayout.module.css'

export default function ProtectedLayout() {
  const { session, checking } = useSession()
  if (checking)
    return (
      <main className={styles.loading} role="status">
        正在恢复家庭会话…
      </main>
    )
  if (!session.authenticated) return <Navigate to="/login" replace />
  return <Outlet />
}
