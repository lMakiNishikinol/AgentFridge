import { z } from 'zod'
import { useState } from 'react'
import type { Food, FoodRemoval } from '@/features/fridge/types/fridge'
import { useAppForm } from '@/shared/forms/useAppForm'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import Modal from '@/shared/components/Modal/Modal'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import styles from './FoodRemoveDialog.module.css'
const schema = z.object({
  reason: z.enum(['吃完', '丢弃', '录入错误', '其他']),
  note: z.string().max(800),
})
export default function FoodRemoveDialog({
  food,
  trigger,
  onClose,
  onRemove,
}: {
  food: Food
  trigger: HTMLElement
  onClose: () => void
  onRemove: (input: FoodRemoval) => Promise<void>
}) {
  const form = useAppForm(schema, {
    defaultValues: { reason: '吃完', note: '' },
  })
  const [error, setError] = useState('')
  const busy = form.formState.isSubmitting
  return (
    <Modal
      title={`移除${food.name}？`}
      description="移出当前库存，不计入摄入量。"
      returnFocus={trigger}
      onClose={() => {
        if (!busy) onClose()
      }}
    >
      <form
        className={styles.form}
        onSubmit={form.handleSubmit(async ({ reason, note }) => {
          try {
            setError('')
            await onRemove({
              id: food.id,
              expectedVersion: food.version,
              reason: note.trim() ? `${reason}：${note.trim()}` : reason,
            })
          } catch (cause) {
            setError(requestErrorMessage(cause))
          }
        })}
      >
        <label>
          移除原因
          <select disabled={busy} {...form.register('reason')}>
            <option>吃完</option>
            <option>丢弃</option>
            <option>录入错误</option>
            <option>其他</option>
          </select>
        </label>
        <Input
          aria-label="补充说明"
          placeholder="补充说明（可选）"
          disabled={busy}
          {...form.register('note')}
        />
        {form.formState.errors.note && (
          <p role="alert">{form.formState.errors.note.message}</p>
        )}
        {error && <p role="alert">{error}</p>}
        <div className={styles.actions}>
          <Button variant="outline" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button type="submit" variant="destructive" disabled={busy}>
            {busy ? '正在移除…' : '确认移除'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
