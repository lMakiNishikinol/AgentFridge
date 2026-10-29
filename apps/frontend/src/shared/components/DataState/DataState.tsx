import { CircleAlert, Inbox, LoaderCircle } from 'lucide-react'
import { Button } from '@/shared/components/ui/Button/Button'
import { apiFailure, requestErrorMessage } from '@/shared/api/apiResponse'
import styles from './DataState.module.css'

export default function DataState({
  kind,
  title,
  error,
  onRetry,
}: {
  kind: 'loading' | 'empty' | 'error'
  title?: string
  error?: unknown
  onRetry?: () => void
}) {
  const trace = apiFailure(error)?.requestId
  return (
    <div className={styles.state} role={kind === 'error' ? 'alert' : 'status'}>
      <span className={styles.icon}>
        {kind === 'loading' ? (
          <LoaderCircle className={styles.spin} size={25} />
        ) : kind === 'error' ? (
          <CircleAlert size={25} />
        ) : (
          <Inbox size={25} />
        )}
      </span>
      <h2>
        {title ??
          (kind === 'loading' ? '正在读取…' : kind === 'empty' ? '暂无记录' : '暂时无法读取')}
      </h2>
      <p>
        {kind === 'error'
          ? requestErrorMessage(error)
          : kind === 'empty'
            ? '新的记录会显示在这里。'
            : '正在整理最新的数据，请稍候。'}
      </p>
      {trace && (
        <label className={styles.trace}>
          查询编号
          <input
            value={trace}
            readOnly
            aria-label="查询 request_id"
            onFocus={(event) => event.currentTarget.select()}
          />
        </label>
      )}
      {onRetry && (
        <Button variant="outline" size="sm" onClick={onRetry}>
          重新读取
        </Button>
      )}
    </div>
  )
}
