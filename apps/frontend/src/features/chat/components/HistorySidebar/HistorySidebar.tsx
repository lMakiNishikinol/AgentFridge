import { useState } from 'react'
import { NavLink } from 'react-router'
import { Dialog } from 'radix-ui'
import { ChevronDown, House, Search, SquarePen, X } from 'lucide-react'
import { agents } from '@/features/chat/config/agents'
import { useConversations } from '@/features/chat/hooks/useChat'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import { useSession } from '@/features/session/hooks/useSession'
import HistoryGroup from '@/features/chat/components/HistoryGroup/HistoryGroup'
import { Input } from '@/shared/components/ui/Input/Input'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './HistorySidebar.module.css'

export default function HistorySidebar({
  mobile = false,
  onSelect,
}: {
  mobile?: boolean
  onSelect?: () => void
}) {
  const [search, setSearch] = useState('')
  const conversations = useConversations()
  const resetDraft = useChatDraftStore((state) => state.reset)
  const { session } = useSession()
  const visible = (conversations.data ?? []).filter((item) =>
    item.title.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()),
  )
  return (
    <div className={styles.sidebar}>
      <header className={styles.header}>
        {mobile && (
          <Dialog.Close asChild>
            <Button variant="ghost" size="icon" aria-label="关闭聊天记录">
              <X size={19} />
            </Button>
          </Dialog.Close>
        )}
        <span className={styles.spaceName}>
          <House size={15} />
          {session.householdName}
        </span>
        <span className={styles.localDot} />
      </header>
      <NavLink
        to="/chat"
        className={styles.newChat}
        onClick={() => {
          resetDraft()
          onSelect?.()
        }}
      >
        <SquarePen size={17} />
        <span>新对话</span>
        <span className={styles.newHint}>＋</span>
      </NavLink>
      <div className={styles.search}>
        <Search size={15} aria-hidden="true" />
        <Input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          aria-label="搜索聊天记录"
          placeholder="搜索对话"
        />
      </div>
      <div className={styles.sectionLabel}>
        聊天记录
        <ChevronDown size={13} />
      </div>
      <div className={styles.groups}>
        {conversations.isPending && (
          <div className={styles.loading} role="status" aria-label="正在读取聊天记录">
            <span />
            <span />
            <span />
          </div>
        )}
        {conversations.isError && (
          <div className={styles.empty}>
            <p>记录暂不可用</p>
            <span>会话服务接入后，将显示此家庭的记录。</span>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                void conversations.refetch()
              }}
            >
              重新读取
            </Button>
          </div>
        )}
        {!conversations.isPending && !conversations.isError && visible.length === 0 && (
          <div className={styles.empty}>
            <p>{search ? '没有匹配的对话' : '从一段新对话开始'}</p>
            <span>{search ? '试试其他关键词。' : '你的聊天记录会保存在这里。'}</span>
          </div>
        )}
        {agents.map((agent) => (
          <HistoryGroup
            key={agent.slug}
            agent={agent}
            conversations={visible.filter((entry) => entry.agent === agent.slug)}
            searching={Boolean(search.trim())}
            onSelect={onSelect}
          />
        ))}
      </div>
      <footer className={styles.footer}>
        <span className={styles.footerDot} />
        {session.mode === 'preview' ? '界面预览' : '家庭共享空间'}
        <span>{session.mode === 'preview' ? '示例记录' : '当前会话'}</span>
      </footer>
    </div>
  )
}
