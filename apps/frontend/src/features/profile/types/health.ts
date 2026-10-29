export interface HealthTarget {
  label: string
  value: string | null
  unit: string
  note: string
}
export interface HealthNeed {
  title: string
  description: string
  source: string
  state: 'reference' | 'pending' | 'confirmed'
}
export interface HealthView {
  mode: 'default' | 'personalized' | 'unknown'
  targets: HealthTarget[]
  needs: HealthNeed[]
  explicit: string[]
  restrictions: string[]
  inferred: string[]
  sources: string[]
  version: number | null
}
