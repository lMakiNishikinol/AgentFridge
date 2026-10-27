import { useForm, type FieldValues, type UseFormProps } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import type { z } from 'zod'

/** Keep Zod input/output types distinct so schema transforms stay type safe. */
export function useAppForm<TInput extends FieldValues, TOutput extends FieldValues = TInput>(
  schema: z.ZodType<TOutput, TInput>,
  options?: Omit<UseFormProps<TInput, unknown, TOutput>, 'resolver'>,
) {
  return useForm<TInput, unknown, TOutput>({
    mode: 'onBlur',
    reValidateMode: 'onChange',
    ...options,
    resolver: zodResolver(schema),
  })
}
