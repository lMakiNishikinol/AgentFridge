import { NavLink } from 'react-router'
import styles from './HomePage.module.css'

export default function HomePage() {
  return (
    <main className={`${styles.page} mx-auto w-full max-w-3xl px-6 py-16`}>
      <title>Home · AgentFridge</title>
      <p className={styles.testLabel}>前端测试页面</p>
      <h1 className="mt-3 text-3xl font-semibold tracking-tight">Home</h1>
      <p className="mt-4 text-slate-600">用于验证前端结构、样式和路由，业务内容尚未接入。</p>
      <nav className={styles.navigation} aria-label="测试页面导航">
        <NavLink className={styles.navLink} to="/about">About</NavLink>
        {import.meta.env.DEV && (
          <>
            <NavLink className={styles.navLink} to="/__dev/error">测试路由抛错</NavLink>
            <NavLink className={styles.navLink} to="/__dev/not-found">测试 404</NavLink>
          </>
        )}
      </nav>
    </main>
  )
}
