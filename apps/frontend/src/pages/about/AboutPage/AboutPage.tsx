import { NavLink } from 'react-router'
import styles from './AboutPage.module.css'

export default function AboutPage() {
  return (
    <main className={`${styles.page} mx-auto w-full max-w-3xl px-6 py-16`}>
      <title>About · AgentFridge</title>
      <p className={styles.testLabel}>前端测试页面</p>
      <h1 className="mt-3 text-3xl font-semibold tracking-tight">About</h1>
      <p className="mt-4 text-slate-600">这是用于验证页面导航的最小测试页。</p>
      <NavLink className={styles.homeLink} to="/">返回 Home</NavLink>
    </main>
  )
}
