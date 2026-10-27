import { Outlet } from 'react-router'
import AppNavigation from '@/app/components/AppNavigation/AppNavigation'
import styles from './AppLayout.module.css'

export default function AppLayout() {
  return (
    <div className={styles.shell}>
      <AppNavigation />
      <div className={styles.content}>
        <Outlet />
      </div>
    </div>
  )
}
