import { useId, useState } from 'react'
import type {
  Recipe,
  Intake,
  RecordIntakeInput,
} from '@/features/recipes/types/recipes'
import { intakeFormSchema } from '@/features/recipes/forms/intakeFormSchema'
import { nutrientLabels } from '@/shared/nutrition/nutrition'
import { useAppForm } from '@/shared/forms/useAppForm'
import { businessDate } from '@/shared/utils/businessTime'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import Modal from '@/shared/components/Modal/Modal'
import { Input } from '@/shared/components/ui/Input/Input'
import { Button } from '@/shared/components/ui/Button/Button'
import { FieldError } from '@/shared/components/ui/FieldError/FieldError'
import styles from './IntakeDialog.module.css'

export default function IntakeDialog({
  recipe,
  initial,
  preview,
  onSave,
  onClose,
  returnFocus,
}: {
  recipe: Recipe | null
  initial?: Intake
  preview: boolean
  onSave: (input: RecordIntakeInput) => Promise<void>
  onClose: () => void
  returnFocus: HTMLElement | null
}) {
  const id = useId()
  const [error, setError] = useState<string | null>(null)
  const [discard, setDiscard] = useState(false)
  const form = useAppForm(intakeFormSchema, {
    defaultValues: {
      name: initial?.name ?? recipe?.name ?? '',
      date: initial?.date ?? businessDate(),
      portion: initial?.portion ?? '',
      energy: initial?.nutrition.energy ?? '',
      protein: initial?.nutrition.protein ?? '',
      fat: initial?.nutrition.fat ?? '',
      carbs: initial?.nutrition.carbs ?? '',
      sodium: initial?.nutrition.sodium ?? '',
    },
  })
  const { isDirty, isSubmitting } = form.formState
  const close = () => {
    if (isSubmitting) return
    if (isDirty) setDiscard(true)
    else onClose()
  }
  const fields = [
    {
      key: 'name',
      label: '食物 / 菜谱名称',
      type: 'text',
      placeholder: '例如：早餐、燕麦饼干',
    },
    { key: 'date', label: '实际食用日期', type: 'date', placeholder: '' },
    {
      key: 'portion',
      label: '本次实际食用份量',
      type: 'text',
      placeholder: '例如：半份、40g',
    },
  ] as const
  return (
    <Modal
      title={
        initial
          ? '修正实际摄入记录'
          : recipe
            ? '记录实际食用'
            : '补录冰箱外饮食'
      }
      description={
        preview
          ? '开发演示：仅保存示例记录，退出后清除。'
          : '记录本次实际食用份量；营养留空表示未知，不会按整份菜谱补齐。'
      }
      onClose={close}
      returnFocus={returnFocus}
    >
      {discard ? (
        <div className={styles.discard}>
          <h3>放弃这次未保存的记录？</h3>
          <Button variant="outline" onClick={() => setDiscard(false)}>
            继续填写
          </Button>
          <Button onClick={onClose}>放弃记录</Button>
        </div>
      ) : (
        <form
          noValidate
          className={styles.form}
          onSubmit={form.handleSubmit(async (values) => {
            setError(null)
            try {
              await onSave({
                ...values,
                recipeId: initial?.recipeId ?? recipe?.id ?? null,
              })
            } catch (failure: unknown) {
              setError(requestErrorMessage(failure))
            }
          })}
        >
          {fields.map((field) => (
            <div className={styles.field} key={field.key}>
              <label htmlFor={`${id}-${field.key}`}>{field.label}</label>
              <Input
                id={`${id}-${field.key}`}
                type={field.type}
                max={field.type === 'date' ? businessDate() : undefined}
                placeholder={field.placeholder}
                {...form.register(field.key)}
                aria-invalid={Boolean(form.formState.errors[field.key])}
                aria-describedby={`${id}-${field.key}-error`}
              />
              <FieldError
                id={`${id}-${field.key}-error`}
                errors={[form.formState.errors[field.key]]}
              />
            </div>
          ))}
          <section className={styles.nutrients}>
            <h3>本次食用总量的营养（可留空）</h3>
            <p>
              按已知标签和实际份量核对后填写。不会自动套用整份菜谱或整包零食的数值。
            </p>
            <div>
              {(['energy', 'protein', 'fat', 'carbs', 'sodium'] as const).map(
                (key) => (
                  <div className={styles.field} key={key}>
                    <label htmlFor={`${id}-${key}`}>
                      {nutrientLabels[key].label}（{nutrientLabels[key].unit}）
                    </label>
                    <Input
                      id={`${id}-${key}`}
                      inputMode="decimal"
                      placeholder="未知"
                      {...form.register(key)}
                      aria-invalid={Boolean(form.formState.errors[key])}
                      aria-describedby={`${id}-${key}-error`}
                    />
                    <FieldError
                      id={`${id}-${key}-error`}
                      errors={[form.formState.errors[key]]}
                    />
                  </div>
                ),
              )}
            </div>
          </section>
          {error && <FieldError>{error}</FieldError>}
          <footer className={styles.footer}>
            <Button
              variant="outline"
              onClick={close}
              disabled={form.formState.isSubmitting}
            >
              取消
            </Button>
            <Button type="submit" disabled={form.formState.isSubmitting}>
              {form.formState.isSubmitting
                ? '正在记录…'
                : preview
                  ? '确认演示摄入'
                  : '确认实际摄入'}
            </Button>
          </footer>
        </form>
      )}
    </Modal>
  )
}
