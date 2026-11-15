import { NavLink } from 'react-router'
import { ArrowUpRight, Sparkles } from 'lucide-react'
import BrandMark from '@/shared/components/BrandMark/BrandMark'
import { Button } from '@/shared/components/ui/Button/Button'
import { mainAgent } from '@/features/chat/config/agents'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import styles from './AboutPage.module.css'

export default function AboutPage() {
  const resetDraft = useChatDraftStore((state) => state.reset)
  return (
    <main className={styles.page}>
      <title>关于 · AgentFridge</title>
      <BrandMark />
      <p className={styles.eyebrow}>FRESH IDEAS FOR EVERYDAY LIFE</p>
      <h1>
        让食材被记得，
        <br />
        让日常有灵感。
      </h1>
      <p className={styles.description}>
        AgentFridge 把冰箱里的食材、餐桌上的选择与家庭饮食偏好连接起来。
        <br />
        从一次简单的对话开始，把生活照顾得更好一点。
      </p>
      <div className={styles.agents}>
        <section>
          <Sparkles size={21} />
          <h2>{mainAgent.label}</h2>
          <p>{mainAgent.description}</p>
          <Button asChild variant="ghost">
            <NavLink to="/chat" onClick={resetDraft}>
              开始对话 <ArrowUpRight size={14} />
            </NavLink>
          </Button>
        </section>
      </div>
      <p className={styles.footer}>家庭共享空间 · AgentFridge</p>
    </main>
  )
}
