import { useRef, useState } from 'react'
import { CircleAlert, Copy, RefreshCw } from 'lucide-react'
import { Button } from '@/shared/components/ui/Button/Button'
import { publicErrorMessage } from '@/shared/api/apiResponse'
import { taskStateLabels, type TaskSnapshot } from '@/features/tasks/api/taskProtocol'
import styles from './TaskStatusCard.module.css'

export default function TaskStatusCard({
  snapshot,
  onRefresh,
  busy = false,
}: {
  snapshot: TaskSnapshot
  onRefresh?: () => void
  busy?: boolean
}) {
  const input = useRef<HTMLInputElement>(null)
  const [copyStatus, setCopyStatus] = useState('')
  const { data, queryRequestId } = snapshot
  const copyRequestId = async () => {
    try {
      if (!navigator.clipboard) throw new Error('clipboard unavailable')
      await navigator.clipboard.writeText(data.request_id)
      setCopyStatus('已复制请求编号')
    } catch {
      input.current?.focus()
      input.current?.select()
      setCopyStatus('请求编号已选中，可手动复制')
    }
  }
  return (
    <section className={styles.card} data-state={data.state} aria-label="任务状态">
      <header>
        <span className={styles.title}>
          {data.state === 'failed' && <CircleAlert size={15} />}
          {taskStateLabels[data.state]}
        </span>
        {onRefresh && (
          <Button variant="ghost" size="sm" onClick={onRefresh} disabled={busy}>
            <RefreshCw size={13} />
            刷新状态
          </Button>
        )}
      </header>
      {data.state === 'failed' && <p role="alert">{publicErrorMessage(data.error?.code ?? '')}</p>}
      {data.state === 'waiting_user' && <p>请根据助手的问题补充信息，当前任务尚未完成。</p>}
      {data.state === 'retryable' && <p>恢复由服务端管理，请勿重复提交同一操作。</p>}
      {data.state === 'succeeded' && data.result?.reply && <p>{data.result.reply}</p>}
      <div className={styles.request}>
        <label>
          原任务请求
          <input
            ref={input}
            readOnly
            aria-label="原任务请求编号"
            value={data.request_id}
            onFocus={(event) => event.target.select()}
          />
        </label>
        <Button
          size="icon"
          variant="ghost"
          aria-label="复制请求编号"
          onClick={() => {
            void copyRequestId()
          }}
        >
          <Copy size={13} />
        </Button>
      </div>
      <p className={styles.trace}>本次查询：{queryRequestId}</p>
      <span className="sr-only" role="status">
        {copyStatus}
      </span>
    </section>
  )
}
