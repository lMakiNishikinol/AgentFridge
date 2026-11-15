import { ArrowUpRight, Leaf, Refrigerator, Sparkles, Utensils } from 'lucide-react'
import type { AgentDefinition } from '@/features/chat/config/agents'
import styles from './ChatWelcome.module.css'

export default function ChatWelcome({
  agent,
  onPrompt,
}: {
  agent: AgentDefinition
  onPrompt: (prompt: string) => void
}) {
  const prompts = [
    {
      title: '给这一餐一点灵感',
      detail: '从手边食材开始，好好吃饭',
      prompt: '帮我想想今晚吃什么，我会补充食材、人数和口味。',
    },
    {
      title: '让食材不被忘记',
      detail: '先聊聊冰箱里现有的食材',
      prompt: '我想看看冰箱里的食材应该怎样安排。',
    },
  ]
  return (
    <section className={styles.welcome}>
      <div className={styles.mark} aria-hidden="true">
        <Refrigerator size={32} strokeWidth={1.3} />
        <span className={styles.sparkle}>
          <Sparkles size={13} />
        </span>
      </div>
      <p className={styles.eyebrow}>食材有归处，生活有灵感</p>
      <h1>{agent.greeting}</h1>
      <p className={styles.description}>
        盘点食材、安排一餐，或者聊聊家庭饮食需求。
      </p>
      <div className={styles.prompts}>
        {prompts.map((prompt, index) => (
          <button
            type="button"
            key={prompt.title}
            className={styles.prompt}
            onClick={() => onPrompt(prompt.prompt)}
          >
            <span className={styles.promptIcon}>
              {index === 0 ? (
                <Utensils size={18} strokeWidth={1.5} />
              ) : (
                <Leaf size={18} strokeWidth={1.5} />
              )}
            </span>
            <span className={styles.promptText}>
              {prompt.title}
              <small>{prompt.detail}</small>
            </span>
            <ArrowUpRight size={14} className={styles.promptArrow} />
          </button>
        ))}
      </div>
      <p className={styles.smallNote}>从一个小问题开始，也很好。</p>
    </section>
  )
}
