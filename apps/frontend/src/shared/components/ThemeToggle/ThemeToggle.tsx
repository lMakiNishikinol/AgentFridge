import { DropdownMenu } from 'radix-ui'
import { Check, Monitor, Moon, Sun } from 'lucide-react'
import { Button } from '@/shared/components/ui/Button/Button'
import { useTheme } from '@/shared/theme/useTheme'
import type { ThemePreference } from '@/shared/theme/theme'
import styles from './ThemeToggle.module.css'

const choices: { value: ThemePreference; label: string }[] = [
  { value: 'light', label: '浅色' },
  { value: 'dark', label: '深色' },
  { value: 'system', label: '跟随系统' },
]

export default function ThemeToggle() {
  const { theme, resolvedTheme, setTheme } = useTheme()
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className={styles.trigger}
          aria-label="切换主题"
          title={`外观：${choices.find((choice) => choice.value === theme)?.label}`}
        >
          {resolvedTheme === 'dark' ? <Moon size={18} /> : <Sun size={18} />}
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          className={styles.menu}
          align="end"
          sideOffset={8}
          collisionPadding={10}
        >
          <DropdownMenu.Label className={styles.label}>外观</DropdownMenu.Label>
          <DropdownMenu.RadioGroup
            value={theme}
            onValueChange={(value) => {
              if (value === 'light' || value === 'dark' || value === 'system') setTheme(value)
            }}
          >
            {choices.map((choice) => (
              <DropdownMenu.RadioItem
                className={styles.item}
                key={choice.value}
                value={choice.value}
              >
                {choice.value === 'light' ? (
                  <Sun size={15} />
                ) : choice.value === 'dark' ? (
                  <Moon size={15} />
                ) : (
                  <Monitor size={15} />
                )}
                <span>{choice.label}</span>
                <DropdownMenu.ItemIndicator className={styles.checked}>
                  <Check size={14} />
                </DropdownMenu.ItemIndicator>
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
