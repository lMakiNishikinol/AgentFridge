import { z } from 'zod'
import { intakeDecimalSchema } from '../types/recipes.ts'
import { businessDate } from '../../../shared/utils/businessTime.ts'

export const intakeFormSchema = z.object({
  name: z.string().trim().min(1, '请填写食物或菜谱名称').max(100),
  date: z.iso
    .date('请选择有效的食用日期')
    .refine((value) => value <= businessDate(), '食用日期不能晚于今天'),
  portion: z.string().trim().min(1, '请填写本次实际食用份量').max(80),
  energy: intakeDecimalSchema,
  protein: intakeDecimalSchema,
  fat: intakeDecimalSchema,
  carbs: intakeDecimalSchema,
  sodium: intakeDecimalSchema,
})
