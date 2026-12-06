import type { HealthNeed, HealthTarget, HealthView } from '../types/health.ts'
import type { HealthTargetData, ProfileData } from '../api/profileProtocol.ts'

// Default mode has no numeric target of its own. These two cards keep the
// layout stable and say "尚未设定" rather than inventing a universal figure.
const UNSET_TARGETS: HealthTarget[] = [
  { label: '每日能量目标', value: null, unit: 'kcal', note: '尚未建立个性化资料，未设统一数值' },
  { label: '每日蛋白质目标', value: null, unit: 'g', note: '尚未建立个性化资料，未设统一数值' },
]

const MISSING_FIELD_LABELS: Record<string, string> = {
  personalized_profile: '尚未建立个性化资料',
}

function toTarget(target: HealthTargetData): HealthTarget {
  return {
    label: target.label,
    value: target.value,
    unit: target.unit,
    note: target.confirmed_at
      ? `已确认 · 来源：${target.source}`
      : `待确认 · 来源：${target.source}`,
  }
}

export function adaptHealthProfile(snapshot: ProfileData): HealthView {
  const needs: HealthNeed[] = [
    ...snapshot.default_reference.needs.map((need) => ({
      title: need.title,
      description: need.description,
      source: need.source,
      state: 'reference' as const,
    })),
    ...snapshot.inferred.map((need) => ({
      title: need.title,
      description: need.description,
      source: `${need.source} · 证据 ${need.evidence_refs.length} 项 · ${need.updated_at}`,
      state: 'pending' as const,
    })),
    ...snapshot.missing_fields.map((field) => ({
      title: '资料待补充',
      description: MISSING_FIELD_LABELS[field] ?? field,
      source: '当前家庭画像记录',
      state: 'reference' as const,
    })),
  ]
  const sources = [...snapshot.sources]
  // Default households have no saved profile sources; the reference itself is
  // still a real, versioned source and is named instead of fabricated.
  if (snapshot.mode === 'default')
    sources.push(
      `默认参考 ${snapshot.default_reference.config_version}：${snapshot.default_reference.source}`,
    )
  return {
    mode: snapshot.mode,
    version: snapshot.profile_version,
    targets: snapshot.targets.length ? snapshot.targets.map(toTarget) : UNSET_TARGETS,
    needs,
    explicit: snapshot.explicit_preferences,
    restrictions: snapshot.restrictions,
    inferred: snapshot.inferred.map((need) => `${need.title}（待确认）`),
    sources,
  }
}
