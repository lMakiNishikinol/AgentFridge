import { useMatch } from 'react-router'
import { Dialog } from 'radix-ui'
import { PanelLeft, ShieldCheck } from 'lucide-react'
import { findAgent } from '@/features/chat/config/agents'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import { useSession } from '@/features/session/hooks/useSession'
import AgentSwitcher from '@/features/chat/components/AgentSwitcher/AgentSwitcher'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './ChatHeader.module.css'

export default function ChatHeader() {
  const match = useMatch('/chat/:agent/:id')
  const draftAgent = useChatDraftStore((state) => state.agent)
  const activeAgent = findAgent(match?.params.agent ?? draftAgent) ?? findAgent('main')!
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
      <AgentSwitcher activeAgent={activeAgent} />
      <span className={styles.agentTag}>
        {activeAgent.slug === 'main' ? '日常灵感' : '饮食与健康'}
      </span>
      <span className={styles.status}>
        <ShieldCheck size={13} />
        {session.mode === 'preview' ? '界面预览' : error ? '连接异常' : '家庭空间'}
      </span>
    </header>
  )
}
