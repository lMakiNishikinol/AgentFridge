// Minimal vertical field layout adapted from shadcn/ui's Field registry source.
import type { ComponentProps } from 'react'
import { cn } from '@/shared/utils/cn'
import styles from './Field.module.css'

export function Field({ className, ...props }: ComponentProps<'div'>) {
  return (
    <div
      role="group"
      data-slot="field"
      className={cn(styles.field, 'group/field flex w-full flex-col gap-2 data-[invalid=true]:text-destructive', className)}
      {...props}
    />
  )
}
