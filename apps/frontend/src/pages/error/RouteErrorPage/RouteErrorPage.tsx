import { useRevalidator, useRouteError } from 'react-router'
import ErrorState from '@/shared/components/ErrorState/ErrorState'
import { getRouteErrorDetails } from '@/shared/utils/routeError'
import styles from './RouteErrorPage.module.css'

export default function RouteErrorPage() {
  const error: unknown = useRouteError()
  const details = getRouteErrorDetails(error)
  const revalidator = useRevalidator()
  const canRetry = details.retryable && details.status !== 404

  return (
    <main className={`${styles.page} px-5 py-10 sm:px-8`}>
      <title>{`${details.status} · AgentFridge`}</title>
      <ErrorState
        status={details.status}
        title={details.title}
        description={details.message}
        requestId={details.requestId}
        onRetry={canRetry ? () => { void revalidator.revalidate() } : undefined}
        isRetrying={revalidator.state === 'loading'}
      />
    </main>
  )
}
