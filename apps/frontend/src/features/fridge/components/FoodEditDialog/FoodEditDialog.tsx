import { useId, useState } from 'react'
import { Camera, ImagePlus } from 'lucide-react'
import { useWatch } from 'react-hook-form'
import type { Food, FoodPatch } from '@/features/fridge/types/fridge'
import { categoryLabels, foodCategories } from '@/features/fridge/types/fridge'
import {
  foodEditSchema,
  photoValidation,
  type FoodEditValues,
} from '@/features/fridge/forms/foodEditSchema'
import PhotoPreview from '@/features/fridge/components/PhotoPreview/PhotoPreview'
import { useAppForm } from '@/shared/forms/useAppForm'
import { businessDate } from '@/shared/utils/businessTime'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import { Button } from '@/shared/components/ui/Button/Button'
import { Input } from '@/shared/components/ui/Input/Input'
import { Textarea } from '@/shared/components/ui/Textarea/Textarea'
import { FieldError } from '@/shared/components/ui/FieldError/FieldError'
import NutritionFacts from '@/shared/components/NutritionFacts/NutritionFacts'
import Modal from '@/shared/components/Modal/Modal'
import styles from './FoodEditDialog.module.css'

export default function FoodEditDialog({
  food,
  preview,
  onSave,
  onClose,
  returnFocus,
}: {
  food: Food
  preview: boolean
  onSave: (input: FoodPatch) => Promise<void>
  onClose: () => void
  returnFocus: HTMLElement | null
}) {
  const id = useId()
  const [photos, setPhotos] = useState<File[]>([])
  const [photoError, setPhotoError] = useState<string | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [discard, setDiscard] = useState(false)
  const form = useAppForm(foodEditSchema, {
    defaultValues: {
      name: food.category === 'unknown' ? '' : food.name,
      category: food.category,
      quantity: food.quantity ?? '',
      unit: food.unit ?? '',
      purchasedAt: food.purchasedAt ?? '',
      cookedAt: food.cookedAt ? businessDate(food.cookedAt) : '',
      openedAt: food.openedAt ? businessDate(food.openedAt) : '',
      note: food.note,
      energy: '',
      basis: '',
      photoCount: 0,
    },
  })
  const category = useWatch({ control: form.control, name: 'category' })
  const { isDirty, isSubmitting } = form.formState
  const close = () => {
    if (isSubmitting) return
    if (isDirty || photos.length) setDiscard(true)
    else onClose()
  }
  const selectPhotos = (files: FileList | null) => {
    const next = [...photos, ...Array.from(files ?? [])]
    const error = photoValidation(next)
    setPhotoError(error)
    if (!error) {
      setPhotos(next)
      form.setValue('photoCount', next.length, { shouldDirty: true, shouldValidate: true })
    }
  }
  const fields: Array<{
    key: Exclude<keyof FoodEditValues, 'photoCount' | 'category'>
    label: string
    type: string
    placeholder: string
  }> = [
    { key: 'name', label: '食物名称', type: 'text', placeholder: '例如：番茄、熟米饭' },
    { key: 'quantity', label: '数量', type: 'text', placeholder: '未知可留空' },
    { key: 'unit', label: '单位', type: 'text', placeholder: 'g、份、袋…' },
    { key: 'purchasedAt', label: '购买日期', type: 'date', placeholder: '' },
    { key: 'cookedAt', label: '制作日期（适用时）', type: 'date', placeholder: '' },
    { key: 'openedAt', label: '开封日期（适用时）', type: 'date', placeholder: '' },
    { key: 'energy', label: '补充热量（kcal）', type: 'text', placeholder: '按标签或已知份量填写' },
    { key: 'basis', label: '热量对应份量', type: 'text', placeholder: '例如：每 100g、每份 40g' },
  ]
  return (
    <Modal
      title={`补充 / 修改 · ${food.name}`}
      description={
        preview
          ? '修改仅保存在本标签页的演示资料，照片不会上传。'
          : '核对事实后提交；照片仅作为补充证据保存，不会自动识别或生成营养。'
      }
      onClose={close}
      returnFocus={returnFocus}
    >
      {discard ? (
        <div className={styles.discard} role="alert">
          <h3>放弃未保存的修改？</h3>
          <p>本次输入和选择的照片将被清除。</p>
          <div>
            <Button variant="outline" onClick={() => setDiscard(false)}>
              继续编辑
            </Button>
            <Button onClick={onClose}>放弃修改</Button>
          </div>
        </div>
      ) : (
        <form
          className={styles.form}
          noValidate
          onSubmit={form.handleSubmit(async (values) => {
            setSaveError(null)
            if (!isDirty && !photos.length) {
              setSaveError('请先修改资料或选择照片。')
              return
            }
            try {
              await onSave({ ...values, id: food.id, expectedVersion: food.version, photos })
            } catch (error: unknown) {
              setSaveError(requestErrorMessage(error))
            }
          })}
        >
          <section className={styles.photoSection}>
            <h3>
              <Camera size={15} />
              拍摄关键部分，或从相册选择
            </h3>
            <p>食物本体、包装名称、营养成分表。配料表不能单独作为热量依据。</p>
            <div className={styles.uploads}>
              <label className={styles.upload}>
                <Camera size={17} />
                拍照
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  capture="environment"
                  aria-label="拍摄食物照片"
                  onChange={(event) => {
                    selectPhotos(event.target.files)
                    event.target.value = ''
                  }}
                />
              </label>
              <label className={styles.upload}>
                <ImagePlus size={17} />
                选择照片
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  multiple
                  aria-label="选择食物照片"
                  onChange={(event) => {
                    selectPhotos(event.target.files)
                    event.target.value = ''
                  }}
                />
              </label>
            </div>
            <p>最多 3 张，每张不超过 5MB；也可以只填写文字。</p>
            {photoError && <FieldError>{photoError}</FieldError>}
            {photos.length > 0 && (
              <div className={styles.previews}>
                {photos.map((photo, index) => (
                  <PhotoPreview
                    key={`${photo.name}-${photo.size}-${photo.lastModified}-${index}`}
                    photo={photo}
                    index={index}
                    onRemove={() => {
                      const next = photos.filter((_, photoIndex) => photoIndex !== index)
                      setPhotos(next)
                      form.setValue('photoCount', next.length, { shouldDirty: true })
                      setPhotoError(null)
                    }}
                  />
                ))}
              </div>
            )}
          </section>
          <div className={styles.fields}>
            <div className={styles.field}>
              <label htmlFor={`${id}-category`}>食品类别</label>
              <select id={`${id}-category`} {...form.register('category')}>
                {foodCategories.map((entry) => (
                  <option key={entry} value={entry}>
                    {categoryLabels[entry]}
                  </option>
                ))}
              </select>
            </div>
            {fields
              .filter(
                (field) =>
                  category !== 'snack' || (field.key !== 'cookedAt' && field.key !== 'openedAt'),
              )
              .map((field) => (
                <div className={styles.field} key={field.key}>
                  <label htmlFor={`${id}-${field.key}`}>{field.label}</label>
                  <Input
                    id={`${id}-${field.key}`}
                    type={field.type}
                    placeholder={field.placeholder}
                    max={field.type === 'date' ? businessDate() : undefined}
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
          </div>
          <div className={styles.field}>
            <label htmlFor={`${id}-note`}>文字补充</label>
            <Textarea
              id={`${id}-note`}
              rows={3}
              placeholder="请输入该食物名称，购买时间，若为零食可以拍摄配料表或标注卡路里。"
              {...form.register('note')}
              aria-invalid={Boolean(form.formState.errors.note)}
              aria-describedby={`${id}-note-error`}
            />
            <FieldError id={`${id}-note-error`} errors={[form.formState.errors.note]} />
          </div>
          <details className={styles.existing}>
            <summary>查看当前营养与保存资料</summary>
            <NutritionFacts nutrition={food.nutrition} />
            <p>
              制作日期：{food.cookedAt ? businessDate(food.cookedAt) : '待补充'} · 开封日期：
              {food.openedAt ? businessDate(food.openedAt) : '待补充'}
            </p>
          </details>
          {saveError && <FieldError>{saveError}</FieldError>}
          <footer className={styles.footer}>
            <Button variant="outline" onClick={close} disabled={form.formState.isSubmitting}>
              取消
            </Button>
            <Button type="submit" disabled={form.formState.isSubmitting || Boolean(photoError)}>
              {form.formState.isSubmitting
                ? '正在保存…'
                : preview
                  ? '保存演示修改'
                  : '提交资料修正'}
            </Button>
          </footer>
        </form>
      )}
    </Modal>
  )
}
