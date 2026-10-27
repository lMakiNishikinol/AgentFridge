import type { ComponentProps } from 'react'
import { cn } from '@/shared/utils/cn'
import styles from './FieldDescription.module.css'

export function FieldDescription({ className, ...props }: ComponentProps<'p'>) {
  return (
    <p
      data-slot="field-description"
      className={cn(styles.fieldDescription, 'text-sm leading-normal text-muted-foreground', className)}
      {...props}
    />
  )
}
