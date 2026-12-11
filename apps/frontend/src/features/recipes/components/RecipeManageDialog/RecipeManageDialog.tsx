import { useState } from 'react'
import { z } from 'zod'
import { useAppForm } from '@/shared/forms/useAppForm'
import type { Recipe, RecipeChange } from '@/features/recipes/types/recipes'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import Modal from '@/shared/components/Modal/Modal'
import { Input } from '@/shared/components/ui/Input/Input'
import { Textarea } from '@/shared/components/ui/Textarea/Textarea'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './RecipeManageDialog.module.css'
const schema = z.object({
  status: z.enum(['accepted', 'prepared', 'eaten']),
  name: z.string().trim().min(1).max(255),
  description: z.string().max(2000),
  reason: z.string().trim().min(1, '请填写原因').max(1000),
})
export default function RecipeManageDialog({
  recipe,
  deleting,
  trigger,
  onClose,
  onSave,
}: {
  recipe: Recipe
  deleting: boolean
  trigger: HTMLElement | null
  onClose: () => void
  onSave: (input: RecipeChange) => Promise<void>
}) {
  const form = useAppForm(schema, {
    defaultValues: {
      status: recipe.status,
      name: recipe.name,
      description: recipe.description,
      reason: deleting ? '删除记录' : '手动修正',
    },
  })
  const [error, setError] = useState('')
  const busy = form.formState.isSubmitting
  return (
    <Modal
      title={deleting ? `删除${recipe.name}？` : '修正菜谱信息'}
      description={
        deleting
          ? '从菜谱历史移除，已有实际摄入记录保留。'
          : '修改标题和说明，已接受的原配方快照保留。'
      }
      returnFocus={trigger}
      onClose={() => {
        if (!busy) onClose()
      }}
    >
      <form
        className={styles.form}
        onSubmit={form.handleSubmit(async (values) => {
          try {
            await onSave({ recipe, deleting, ...values })
          } catch (cause) {
            setError(requestErrorMessage(cause))
          }
        })}
      >
        {!deleting && <label>历史状态（不新增摄入）<select aria-label="菜谱历史状态" {...form.register('status')}><option value="accepted">已接受</option><option value="prepared">已制作</option><option value="eaten">已食用</option></select></label>}
        {!deleting && (
          <>
            <label>
              菜谱名称
              <Input aria-label="菜谱名称" {...form.register('name')} />
            </label>
            <label>
              说明
              <Textarea
                aria-label="菜谱说明"
                {...form.register('description')}
              />
            </label>
          </>
        )}
        <label>
          原因
          <Input aria-label="操作原因" {...form.register('reason')} />
        </label>
        {Object.values(form.formState.errors).map((issue, index) => (
          <p key={index} role="alert">
            {issue.message}
          </p>
        ))}
        {error && <p role="alert">{error}</p>}
        <div className={styles.actions}>
          <Button variant="outline" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button
            type="submit"
            variant={deleting ? 'destructive' : 'default'}
            disabled={busy}
          >
            {deleting ? '确认删除' : '保存修正'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
