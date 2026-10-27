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
  const health = agent.slug === 'health'
  const prompts = health
    ? [
        {
          title: '聊聊我的饮食习惯',
          detail: '让日常饮食更贴合自己',
          prompt: '我想和你聊聊我的饮食习惯。',
        },
        {
          title: '从家庭偏好开始',
          detail: '先了解，再一起做选择',
          prompt: '我想补充家庭的饮食偏好，请引导我说明。',
        },
      ]
    : [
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
        {health ? (
          <Leaf size={31} strokeWidth={1.3} />
        ) : (
          <Refrigerator size={32} strokeWidth={1.3} />
        )}
        <span className={styles.sparkle}>
          <Sparkles size={13} />
        </span>
      </div>
      <p className={styles.eyebrow}>{health ? '照顾自己，从日常开始' : '食材有归处，生活有灵感'}</p>
      <h1>{agent.greeting}</h1>
      <p className={styles.description}>
        {health
          ? '聊聊你的饮食习惯与偏好，一起把日子过得更有滋味。'
          : '盘点食材、安排一餐，或者和我聊聊今天想吃什么。'}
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
