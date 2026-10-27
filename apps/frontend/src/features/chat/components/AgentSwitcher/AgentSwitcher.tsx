import { NavLink } from 'react-router'
import { DropdownMenu } from 'radix-ui'
import { Check, ChevronDown, HeartPulse, Sparkles } from 'lucide-react'
import { agents, type AgentDefinition } from '@/features/chat/config/agents'
import { useChatDraftStore } from '@/features/chat/stores/useChatDraftStore'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './AgentSwitcher.module.css'

export default function AgentSwitcher({ activeAgent }: { activeAgent: AgentDefinition }) {
  const resetDraft = useChatDraftStore((state) => state.reset)
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <Button variant="ghost" className={styles.trigger} aria-label="切换助手">
          {activeAgent.label}
          <ChevronDown size={14} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className={styles.menu} sideOffset={8} align="start">
          <DropdownMenu.Label className={styles.menuLabel}>
            选择一位助手，开始新对话
          </DropdownMenu.Label>
          {agents.map((agent) => (
            <DropdownMenu.Item key={agent.slug} asChild>
              <NavLink to="/chat" onClick={() => resetDraft(agent.slug)} className={styles.item}>
                {agent.slug === 'health' ? <HeartPulse size={18} /> : <Sparkles size={18} />}
                <span>
                  {agent.label}
                  <small>{agent.description}</small>
                </span>
                {activeAgent.slug === agent.slug && <Check size={14} className={styles.check} />}
              </NavLink>
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
