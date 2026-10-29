import { FlaskConical, Info } from 'lucide-react'
import styles from './DataNotice.module.css'

export default function DataNotice({
  preview,
  children,
}: {
  preview: boolean
  children: React.ReactNode
}) {
  return (
    <div className={styles.notice}>
      {preview ? (
        <FlaskConical size={16} aria-hidden="true" />
      ) : (
        <Info size={16} aria-hidden="true" />
      )}
      <p>
        <strong>{preview ? '开发演示' : '当前家庭数据'}</strong>
        {children}
      </p>
    </div>
  )
}
