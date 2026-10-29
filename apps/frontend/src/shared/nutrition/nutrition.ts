import { z } from 'zod'

export const decimalSchema = z.string().regex(/^\d+(?:\.\d+)?$/)
export const nutritionSchema = z.object({
  energy: decimalSchema.nullable(),
  protein: decimalSchema.nullable(),
  fat: decimalSchema.nullable(),
  carbs: decimalSchema.nullable(),
  sodium: decimalSchema.nullable(),
  basis: z.string(),
  source: z.string(),
})
export type Nutrition = z.infer<typeof nutritionSchema>
export const nutrientLabels = {
  energy: { label: '能量', unit: 'kcal' },
  protein: { label: '蛋白质', unit: 'g' },
  fat: { label: '脂肪', unit: 'g' },
  carbs: { label: '碳水化合物', unit: 'g' },
  sodium: { label: '钠', unit: 'mg' },
} as const

export function displayDecimal(value: string | null | undefined): string {
  return value == null ? '未知' : value.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '')
}

// Exact arithmetic for development fixtures only. Production totals come from the backend.
export function sumKnownDecimals(values: Array<string | null>): string | null {
  const known = values.filter((value): value is string => value !== null)
  if (!known.length) return null
  const scale = Math.max(...known.map((value) => value.split('.')[1]?.length ?? 0))
  const sum = known.reduce((total, value) => {
    const [whole = '0', fraction = ''] = value.split('.')
    return total + BigInt(whole + fraction.padEnd(scale, '0'))
  }, 0n)
  const text = sum.toString().padStart(scale + 1, '0')
  return scale ? displayDecimal(`${text.slice(0, -scale)}.${text.slice(-scale)}`) : text
}
