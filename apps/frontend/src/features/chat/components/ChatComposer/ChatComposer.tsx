import { ArrowUp, Loader2 } from 'lucide-react'
import type { UseFormReturn } from 'react-hook-form'
import { Button } from '@/shared/components/ui/Button/Button'
import { Textarea } from '@/shared/components/ui/Textarea/Textarea'
import { FieldError } from '@/shared/components/ui/FieldError/FieldError'
import styles from './ChatComposer.module.css'

export interface MessageValues {
  message: string
}
interface ChatComposerProps {
  form: UseFormReturn<MessageValues, unknown, MessageValues>
  onSend: (values: MessageValues) => Promise<void>
  agentName: string
  preview: boolean
  disabled?: boolean
  error?: string
}

export default function ChatComposer({
  form,
  onSend,
  agentName,
  preview,
  disabled,
  error,
}: ChatComposerProps) {
  const busy = form.formState.isSubmitting
  return (
    <div className={styles.wrapper}>
      <form noValidate className={styles.composer} onSubmit={form.handleSubmit(onSend)}>
        <Textarea
          id="chat-message"
          aria-label="发送给助手的消息"
          aria-invalid={Boolean(form.formState.errors.message)}
          aria-describedby={form.formState.errors.message ? 'chat-message-error' : undefined}
          placeholder="聊聊今天想吃什么，或问问你的冰箱…"
          rows={2}
          {...form.register('message')}
          disabled={disabled || busy}
          className={styles.textarea}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault()
              if (!disabled && !busy) void form.handleSubmit(onSend)()
            }
          }}
        />
        <div className={styles.toolbar}>
          <span className={styles.agentName}>
            <span />
            {agentName}
          </span>
          <span className={styles.keyboardHint}>Shift + Enter 换行</span>
          <Button
            type="submit"
            size="icon"
            className={styles.sendButton}
            aria-label="发送消息"
            disabled={disabled || busy}
          >
            {busy ? <Loader2 className={styles.spinner} size={17} /> : <ArrowUp size={18} />}
          </Button>
        </div>
      </form>
      <FieldError
        id="chat-message-error"
        errors={[form.formState.errors.message]}
        className={styles.fieldError}
      />
      {error && (
        <p role="alert" className={styles.error}>
          {error}
        </p>
      )}
      <p className={styles.note}>
        {preview ? '界面预览 · 示例回复未连接真实助手' : 'AgentFridge · 留住新鲜，也留住灵感'}
      </p>
    </div>
  )
}
