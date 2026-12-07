import { z } from 'zod'
import { foodCategories } from '../types/fridge.ts'
import { businessDate } from '../../../shared/utils/businessTime.ts'

// Backend lots accept at most 14 integer digits and 4 decimal places.
const optionalDecimal = z
  .string()
  .refine(
    (value) => value === '' || /^\d{1,14}(?:\.\d{1,4})?$/.test(value),
    '请输入非负数，最多 14 位整数、4 位小数',
  )
const optionalDate = z
  .union([z.literal(''), z.iso.date('请选择有效日期')])
  .refine((value) => !value || value <= businessDate(), '日期不能晚于今天')
export const foodEditSchema = z
  .object({
    name: z.string().trim().max(100, '名称最多 100 字'),
    category: z.enum(foodCategories),
    quantity: optionalDecimal,
    unit: z.string().trim().max(20),
    purchasedAt: optionalDate,
    cookedAt: optionalDate,
    openedAt: optionalDate,
    note: z.string().trim().max(1000, '补充说明最多 1000 字'),
    energy: optionalDecimal,
    basis: z.string().trim().max(80),
    photoCount: z.number().int().min(0).max(3),
  })
  .superRefine((value, context) => {
    if (!value.name && !value.note && !value.photoCount)
      context.addIssue({
        code: 'custom',
        path: ['note'],
        message: '请填写食物名称、补充说明或选择照片',
      })
    if (value.energy && !value.basis)
      context.addIssue({
        code: 'custom',
        path: ['basis'],
        message: '请填写热量对应的份量，例如每 100g',
      })
    if (value.quantity && !value.unit)
      context.addIssue({ code: 'custom', path: ['unit'], message: '请填写数量单位' })
    if (value.quantity && /^0+(?:\.0+)?$/.test(value.quantity))
      context.addIssue({
        code: 'custom',
        path: ['quantity'],
        message: '数量需大于零；库存清空需通过独立记录处理',
      })
  })
export type FoodEditValues = z.infer<typeof foodEditSchema>

export function photoValidation(files: Array<Pick<File, 'size' | 'type'>>): string | null {
  if (files.length > 3) return '最多选择 3 张照片'
  if (files.some((file) => file.size > 5 * 1024 * 1024)) return '每张照片不能超过 5MB'
  if (files.some((file) => !['image/jpeg', 'image/png', 'image/webp'].includes(file.type)))
    return '请选择 JPEG、PNG 或 WebP 图片'
  return null
}
