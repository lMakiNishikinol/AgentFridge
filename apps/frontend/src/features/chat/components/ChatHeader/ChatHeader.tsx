import { Dialog } from 'radix-ui'
import { PanelLeft, ShieldCheck } from 'lucide-react'
import { mainAgent } from '@/features/chat/config/agents'
import { useSession } from '@/features/session/hooks/useSession'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './ChatHeader.module.css'

export default function ChatHeader() {
  const { session, error } = useSession()
  return (
    <header className={styles.header}>
      <Dialog.Trigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className={styles.historyButton}
          aria-label="展开聊天记录"
        >
          <PanelLeft size={20} />
        </Button>
      </Dialog.Trigger>
      <span className="text-sm font-medium">{mainAgent.label}</span>
      <span className={styles.agentTag}>食材 · 菜谱 · 饮食需求</span>
      <span className={styles.status}>
        <ShieldCheck size={13} />
        {session.mode === 'preview' ? '界面预览' : error ? '连接异常' : '家庭空间'}
      </span>
    </header>
  )
}
