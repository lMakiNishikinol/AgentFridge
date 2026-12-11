import { useState } from 'react'
import { z } from 'zod'
import { useAppForm } from '@/shared/forms/useAppForm'
import type { Intake, IntakeChange } from '@/features/recipes/types/recipes'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import Modal from '@/shared/components/Modal/Modal'
import { Input } from '@/shared/components/ui/Input/Input'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './IntakeDeleteDialog.module.css'
const schema = z.object({
  reason: z.string().trim().min(1, '请填写原因').max(1000),
})
export default function IntakeDeleteDialog({
  intake,
  trigger,
  onClose,
  onSave,
}: {
  intake: Intake
  trigger: HTMLElement
  onClose: () => void
  onSave: (input: IntakeChange) => Promise<void>
}) {
  const form = useAppForm(schema, {
    defaultValues: { reason: '删除错误摄入记录' },
  })
  const [error, setError] = useState('')
  const busy = form.formState.isSubmitting
  return (
    <Modal
      title={`删除${intake.name}的摄入记录？`}
      description="删除后不再计入营养汇总。"
      returnFocus={trigger}
      onClose={() => {
        if (!busy) onClose()
      }}
    >
      <form
        className={styles.form}
        onSubmit={form.handleSubmit(async ({ reason }) => {
          try {
            await onSave({ intake, deleting: true, reason })
          } catch (cause) {
            setError(requestErrorMessage(cause))
          }
        })}
      >
        <Input aria-label="删除原因" {...form.register('reason')} />
        {form.formState.errors.reason && (
          <p role="alert">{form.formState.errors.reason.message}</p>
        )}
        {error && <p role="alert">{error}</p>}
        <Button type="submit" variant="destructive" disabled={busy}>
          确认删除
        </Button>
      </form>
    </Modal>
  )
}
