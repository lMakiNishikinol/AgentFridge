import { ClipboardList, HeartPulse, Leaf, ShieldCheck } from 'lucide-react'
import { profileValues } from '@/features/profile/utils/profileValues'
import styles from './ProfileSection.module.css'

interface ProfileSectionProps {
  title: string
  description: string
  kind: 'preferences' | 'restrictions' | 'targets' | 'inferred'
  value: unknown
  loaded: boolean
}

export default function ProfileSection({
  title,
  description,
  kind,
  value,
  loaded,
}: ProfileSectionProps) {
  return (
    <section className={styles.section}>
      <div className={styles.icon}>
        {kind === 'preferences' ? (
          <Leaf size={20} />
        ) : kind === 'restrictions' ? (
          <ShieldCheck size={20} />
        ) : kind === 'targets' ? (
          <HeartPulse size={20} />
        ) : (
          <ClipboardList size={20} />
        )}
      </div>
      <h2>{title}</h2>
      <p>{description}</p>
      <ul>
        {(loaded ? profileValues(value) : ['尚未获取']).map((entry, index) => (
          <li key={`${index}-${entry}`}>{entry}</li>
        ))}
      </ul>
    </section>
  )
}
