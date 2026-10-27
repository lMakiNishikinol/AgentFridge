import { NavLink } from 'react-router'
import { ArrowUpRight, HeartPulse, Sparkles } from 'lucide-react'
import BrandMark from '@/shared/components/BrandMark/BrandMark'
import { Button } from '@/shared/components/ui/Button/Button'
import { agents } from '@/features/chat/config/agents'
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
        {agents.map((agent) => (
          <section key={agent.slug}>
            {agent.slug === 'main' ? <Sparkles size={21} /> : <HeartPulse size={21} />}
            <h2>{agent.label}</h2>
            <p>{agent.description}</p>
            <Button asChild variant="ghost">
              <NavLink to="/chat" onClick={() => resetDraft(agent.slug)}>
                开始对话 <ArrowUpRight size={14} />
              </NavLink>
            </Button>
          </section>
        ))}
      </div>
      <p className={styles.footer}>家庭共享空间 · AgentFridge</p>
    </main>
  )
}
