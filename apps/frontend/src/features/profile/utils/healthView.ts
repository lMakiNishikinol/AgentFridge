import type { HealthView } from '../types/health.ts'
import { profileValues } from './profileValues.ts'

export function adaptHealthProfile(snapshot: {
  targets: unknown
  explicit_preferences: unknown
  restrictions: unknown
  inferred: unknown
  sources: unknown
  profile_version: number
}): HealthView {
  // W12 sub-models and default/personalized metadata are not frozen. Preserve facts without guessing precision.
  return {
    mode: 'unknown',
    version: snapshot.profile_version,
    targets: [
      { label: '每日能量目标', value: null, unit: 'kcal', note: '具体目标见下方已返回资料' },
      { label: '每日蛋白质目标', value: null, unit: 'g', note: '具体目标见下方已返回资料' },
    ],
    needs: profileValues(snapshot.targets).map((description) => ({
      title: '已返回的目标资料',
      description,
      source: '当前家庭画像，确认状态待核实',
      state: 'reference' as const,
    })),
    explicit: profileValues(snapshot.explicit_preferences),
    restrictions: profileValues(snapshot.restrictions),
    inferred: profileValues(snapshot.inferred),
    sources: profileValues(snapshot.sources),
  }
}
