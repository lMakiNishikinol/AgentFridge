import type { ComponentProps } from 'react'
import { cn } from '@/shared/utils/cn'
import styles from './FieldError.module.css'

type FieldErrorProps = ComponentProps<'div'> & { errors?: Array<{ message?: string } | undefined> }

export function FieldError({ className, children, errors, ...props }: FieldErrorProps) {
  const messages = [...new Set(errors?.flatMap((error) => error?.message ? [error.message] : []) ?? [])]
  if (!children && messages.length === 0) return null

  return (
    <div
      role="alert"
      data-slot="field-error"
      className={cn(styles.fieldError, 'text-sm text-destructive', className)}
      {...props}
    >
      {children ?? messages.map((message) => <p key={message}>{message}</p>)}
    </div>
  )
}
