import ErrorState from '@/shared/components/ErrorState/ErrorState'
import styles from './NotFoundPage.module.css'

export default function NotFoundPage() {
  return (
    <main className={`${styles.page} px-5 py-10 sm:px-8`}>
      <title>404 · AgentFridge</title>
      <ErrorState
        status={404}
        title="没有找到这个页面"
        description="链接可能已变更，或地址输入有误。请检查地址，或返回首页继续浏览。"
      />
    </main>
  )
}
