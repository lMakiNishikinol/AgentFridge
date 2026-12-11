import { useQuery } from '@tanstack/react-query'
import { z } from 'zod'
import { http } from '@/shared/api/http'
import { readApiData } from '@/shared/api/apiResponse'
import { queryKeys } from '@/shared/query/queryKeys'
import { useSession } from '@/features/session/hooks/useSession'

export const proposalSummarySchema = z.object({
  result_ref: z.string().min(1),
  kind: z.enum(['meal', 'health', 'profile_inference']),
  state: z.enum([
    'draft',
    'needs_input',
    'reviewed',
    'confirmed',
    'rejected',
    'expired',
  ]),
  review_status: z.string(),
  title: z.string().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string(),
})
export type ProposalSummary = z.infer<typeof proposalSummarySchema>

export const REVIEW_PENDING_LIMIT = 20

/** 聊天侧栏的待处理提案：已复核（state=reviewed）且尚未确认/拒绝。 */
export function usePendingProposals() {
  const { session } = useSession()
  const scope = session.mode === 'preview' ? 'preview' : 'household'
  return useQuery({
    // 复用既有 proposals 键族：提案确认/拒绝时的 scope 失效会一并刷新这一组。
    queryKey: [...queryKeys.proposals(scope), 'review-pending'],
    enabled: session.mode === 'api' && session.authenticated,
    queryFn: async ({ signal }) =>
      readApiData(
        (
          await http.get<unknown>('/proposals', {
            params: { state: 'reviewed', limit: REVIEW_PENDING_LIMIT },
            signal,
          })
        ).data,
        z.array(proposalSummarySchema),
      ),
    retry: false,
  })
}
