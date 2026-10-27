import { useQuery } from '@tanstack/react-query'
import { getTask } from '@/features/tasks/api/taskApi'
import TaskStatusCard from '@/features/tasks/components/TaskStatusCard/TaskStatusCard'
import { useSession } from '@/features/session/hooks/useSession'
import { apiFailure, requestErrorMessage } from '@/shared/api/apiResponse'
import { queryKeys } from '@/shared/query/queryKeys'
import { Button } from '@/shared/components/ui/Button/Button'
import styles from './TaskStatus.module.css'

export default function TaskStatus({ taskId }: { taskId: string | null | undefined }) {
  const { session } = useSession()
  const task = useQuery({
    queryKey: queryKeys.task('household', taskId ?? ''),
    queryFn: ({ signal }) => getTask(taskId!, signal),
    enabled: Boolean(taskId) && session.authenticated && session.mode === 'api',
  })
  if (!taskId || session.mode !== 'api') return null
  if (task.isPending)
    return (
      <p className={styles.message} role="status">
        正在读取任务状态…
      </p>
    )
  if (task.isError)
    return (
      <section className={styles.message} role="alert">
        <p>{requestErrorMessage(task.error)}</p>
        {apiFailure(task.error)?.requestId && (
          <p>本次查询编号：{apiFailure(task.error)?.requestId}</p>
        )}
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            void task.refetch()
          }}
        >
          重新读取
        </Button>
      </section>
    )
  return (
    <TaskStatusCard
      snapshot={task.data}
      busy={task.isFetching}
      onRefresh={() => {
        void task.refetch()
      }}
    />
  )
}
