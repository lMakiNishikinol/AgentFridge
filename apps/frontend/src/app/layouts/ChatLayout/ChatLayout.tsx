import { useState } from 'react'
import { Outlet, useLocation } from 'react-router'
import { Dialog } from 'radix-ui'
import ChatHeader from '@/features/chat/components/ChatHeader/ChatHeader'
import HistorySidebar from '@/features/chat/components/HistorySidebar/HistorySidebar'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import styles from './ChatLayout.module.css'

export default function ChatLayout() {
  const [historyOpen, setHistoryOpen] = useState(false)
  const routeLocation = useLocation()
  const draftRevision = useChatDraftStore((state) => state.revision)
  return (
    <Dialog.Root open={historyOpen} onOpenChange={setHistoryOpen}>
      <div className={styles.layout}>
        <aside className={styles.desktopHistory} aria-label="聊天记录">
          <HistorySidebar />
        </aside>
        <div className={styles.chatMain}>
          <ChatHeader />
          <Outlet key={`${routeLocation.pathname}:${draftRevision}`} />
        </div>
      </div>
      <Dialog.Portal>
        <Dialog.Overlay className={styles.overlay} />
        <Dialog.Content className={styles.fullscreenHistory}>
          <Dialog.Title className="sr-only">聊天记录</Dialog.Title>
          <Dialog.Description className="sr-only">
            按助手分组的聊天记录，选择记录打开，或使用关闭按钮与 Esc 返回对话。
          </Dialog.Description>
          <HistorySidebar mobile onSelect={() => setHistoryOpen(false)} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
