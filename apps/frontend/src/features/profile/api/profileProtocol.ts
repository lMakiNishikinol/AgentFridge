import { z } from 'zod'
import { readApiData } from '../../../shared/api/apiResponse.ts'

// The server owns every metric's basis and source; the browser only validates
// the frozen W12 shape so a changed contract fails loudly instead of guessing.
const decimalString = z.string().regex(/^[0-9]{1,10}(?:\.[0-9]{1,4})?$/)

export const healthTargetSchema = z.object({
  label: z.string().min(1),
  value: decimalString.nullable(),
  unit: z.string().min(1),
  source: z.string().min(1),
  confirmed_at: z.iso.datetime({ offset: true }).nullable().optional(),
})

export const inferredNeedSchema = z.object({
  title: z.string().min(1),
  description: z.string(),
  source: z.string().min(1),
  evidence_refs: z.array(z.string()),
  updated_at: z.iso.datetime({ offset: true }),
  state: z.literal('pending_confirmation'),
})

export const referenceNeedSchema = z.object({
  title: z.string().min(1),
  description: z.string(),
  source: z.string().min(1),
  state: z.literal('reference'),
})

export const defaultReferenceSchema = z.object({
  config_version: z.string().min(1),
  applicable_to: z.string().min(1),
  source: z.string().min(1),
  targets: z.array(healthTargetSchema),
  needs: z.array(referenceNeedSchema),
})

export const profileSchema = z.object({
  profile_version: z.number().int().nonnegative(),
  scope: z.literal('household'),
  mode: z.enum(['default', 'personalized']),
  label: z.string().min(1),
  explicit_preferences: z.array(z.string()),
  restrictions: z.array(z.string()),
  targets: z.array(healthTargetSchema),
  inferred: z.array(inferredNeedSchema),
  sources: z.array(z.string()),
  default_reference: defaultReferenceSchema,
  missing_fields: z.array(z.string()),
})

export type ProfileData = z.infer<typeof profileSchema>
export type HealthTargetData = z.infer<typeof healthTargetSchema>

export function readProfile(body: unknown): ProfileData {
  return readApiData(body, profileSchema)
}
