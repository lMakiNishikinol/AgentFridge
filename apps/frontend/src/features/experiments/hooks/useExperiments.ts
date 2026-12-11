import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '@/features/session/hooks/useSession'
import {
  createExperiment,
  getExperiment,
  listExperiments,
  promoteExperiment,
  recordExperimentRating,
  recordExperimentTrial,
} from '@/features/experiments/api/experimentsApi'
import {
  experimentPageSize,
  nextExperimentOffset,
} from '@/features/experiments/api/experimentsProtocol'
import type {
  CreateExperimentInput,
  ExperimentState,
  RatingInput,
  TrialInput,
} from '@/features/experiments/types/experiments'
import { queryKeys } from '@/shared/query/queryKeys'

// 预览模式不读写真实实验记录；与 recipes/proposals 使用同一 scope 约定。
function useExperimentsScope() {
  const { session } = useSession()
  return {
    scope: session.mode === 'preview' ? 'preview' : 'household',
    available: session.mode === 'api' && session.authenticated,
  }
}

/**
 * 分页列表：limit 固定 20，offset 由已取到的条数推进。
 * state 在 queryKey 里，筛选一变就是一条新查询，offset 自然从 0 重新开始。
 */
export function useExperiments(state: ExperimentState | 'all') {
  const { scope, available } = useExperimentsScope()
  const query = useInfiniteQuery({
    // 嵌套在 experiments 前缀下，写操作失效整个前缀即可覆盖所有筛选与分页。
    queryKey: [...queryKeys.experiments(scope), 'list', state],
    queryFn: ({ pageParam, signal }) =>
      listExperiments(
        {
          state: state === 'all' ? undefined : state,
          limit: experimentPageSize,
          offset: pageParam,
        },
        signal,
      ),
    initialPageParam: 0,
    getNextPageParam: (_lastPage, allPages) => nextExperimentOffset(allPages),
    enabled: available,
    retry: false,
  })
  return { query, available }
}

export function useExperimentDetail(experimentRef: string, enabled: boolean) {
  const { scope, available } = useExperimentsScope()
  return useQuery({
    queryKey: queryKeys.experiment(scope, experimentRef),
    queryFn: ({ signal }) => getExperiment(experimentRef, signal),
    enabled: available && enabled,
    retry: false,
  })
}

export function useExperimentCreate() {
  const { scope } = useExperimentsScope()
  const client = useQueryClient()
  return useMutation({
    gcTime: 0,
    mutationFn: (input: CreateExperimentInput) => createExperiment(input),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: queryKeys.experiments(scope) }),
  })
}

/** 卡片上的三个动作：记录试做、评价、转历史。 */
export function useExperimentActions() {
  const { scope } = useExperimentsScope()
  const client = useQueryClient()
  const refresh = () =>
    client.invalidateQueries({ queryKey: queryKeys.experiments(scope) })
  const trial = useMutation({
    gcTime: 0,
    mutationFn: ({
      experimentRef,
      input,
    }: {
      experimentRef: string
      input: TrialInput
    }) => recordExperimentTrial(experimentRef, input),
    onSuccess: refresh,
  })
  const rating = useMutation({
    gcTime: 0,
    mutationFn: ({
      experimentRef,
      input,
    }: {
      experimentRef: string
      input: RatingInput
    }) => recordExperimentRating(experimentRef, input),
    onSuccess: refresh,
  })
  const promote = useMutation({
    gcTime: 0,
    mutationFn: (experimentRef: string) => promoteExperiment(experimentRef),
    onSuccess: refresh,
  })
  return { trial, rating, promote }
}
