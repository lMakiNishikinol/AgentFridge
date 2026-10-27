// Adapted from the official shadcn/ui new-york-v4 Button registry source.
import type { ComponentProps } from 'react'
import type { VariantProps } from 'class-variance-authority'
import { Slot } from 'radix-ui'
import { cn } from '@/shared/utils/cn'
import { buttonVariants } from './buttonVariants'
import styles from './Button.module.css'

type ButtonProps = ComponentProps<'button'> & VariantProps<typeof buttonVariants> & { asChild?: boolean }

export function Button({ className, variant, size, asChild = false, type, ...props }: ButtonProps) {
  const Component = asChild ? Slot.Root : 'button'
  return (
    <Component
      data-slot="button"
      type={asChild ? type : (type ?? 'button')}
      className={cn(styles.button, buttonVariants({ variant, size }), className)}
      {...props}
    />
  )
}
