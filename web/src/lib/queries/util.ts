import { hashKey, useMutation, useQueryClient, type Query, type QueryKey, type UseMutationOptions } from '@tanstack/react-query'
import { toast } from '@/components/ui/toast'
import { errorMessage } from '../api'

type MutOpts<TData, TVars> = Omit<UseMutationOptions<TData, Error, TVars>, 'mutationFn'> & {
  /** Query key prefixes to invalidate after success (a function: read when the call succeeds, see unlessBus). */
  invalidate?: readonly QueryKey[] | (() => readonly QueryKey[])
  /** Toast shown on success (string or builder). */
  successToast?: string | ((data: TData, vars: TVars) => string | null)
  /** Show a toast on error (default true). Set false when the form shows the error inline. */
  errorToast?: boolean
  /**
   * Instant UI for toggles and small edits: patches the cached queries under each key prefix before the request
   * is sent, puts them back if it fails. The server's answer / the invalidation then reconciles.
   */
  optimistic?: (vars: TVars) => Optimistic[]
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Optimistic = { key: QueryKey; update: (old: any) => any }
type Snapshot = [QueryKey, unknown][]

/**
 * useMutation with the app conventions: invalidation of related queries and toasts.
 * Inline form errors: pass `errorToast: false` and read `mutation.error`.
 */
export function useMut<TData, TVars = void>(fn: (vars: TVars) => Promise<TData>, opts: MutOpts<TData, TVars> = {}) {
  const qc = useQueryClient()
  const { invalidate, successToast, errorToast = true, onSuccess, onError, optimistic, ...rest } = opts
  return useMutation<TData, Error, TVars>({
    mutationFn: fn,
    ...rest,
    ...(optimistic && {
      onMutate: async (vars: TVars) => {
        const patchEach = async (patches: Optimistic[]) => {
          await Promise.all(patches.map((o) => qc.cancelQueries({ queryKey: o.key })))
          const snapshot: Snapshot = []
          for (const o of patches) {
            for (const [key, data] of qc.getQueriesData({ queryKey: o.key })) {
              snapshot.push([key, data])
              if (data !== undefined) qc.setQueryData(key, o.update(data))
            }
          }
          return { snapshot }
        }
        const patches = optimistic(vars)
        if (patches.some((o) => o.key.some((k) => k !== null && typeof k === 'object'))) return patchEach(patches) // partial object match: React Query's own
        // One pass over the cache for all the patches (a "mark all as read" makes ~100): the queries under each
        // prefix, found by the hashes of their own prefixes, each patched in the patches' order, snapshot once.
        const byPrefix = new Map<string, number[]>()
        patches.forEach((o, i) => byPrefix.set(hashKey(o.key), [...(byPrefix.get(hashKey(o.key)) || []), i]))
        const hit = new Map<Query, number[]>()
        for (const q of qc.getQueryCache().getAll()) {
          const idx: number[] = []
          for (let n = 1; n <= q.queryKey.length; n++) idx.push(...(byPrefix.get(hashKey(q.queryKey.slice(0, n))) || []))
          if (idx.length) hit.set(q, idx.sort((a, b) => a - b))
        }
        await qc.cancelQueries({ predicate: (q) => hit.has(q) })
        const snapshot: Snapshot = []
        for (const [q, idx] of hit) {
          const data = q.state.data
          snapshot.push([q.queryKey, data])
          if (data !== undefined) qc.setQueryData(q.queryKey, idx.reduce((d, i) => patches[i].update(d), data))
        }
        return { snapshot }
      },
    }),
    onSuccess: async (data, vars, ...more) => {
      // The hook's own onSuccess first (it usually writes the server's answer into the cache): the screen shows
      // the result right away instead of after every invalidated query has been fetched again.
      const out = await onSuccess?.(data, vars, ...more)
      const keys = typeof invalidate === 'function' ? invalidate() : invalidate
      if (keys) await Promise.all(keys.map((k) => qc.invalidateQueries({ queryKey: k })))
      if (successToast) {
        const msg = typeof successToast === 'function' ? successToast(data, vars) : successToast
        if (msg) toast.success(msg)
      }
      return out
    },
    onError: (err, vars, ctx, ...more) => {
      // Refused: the optimistic change goes back (the toast says why).
      const snap = (ctx as { snapshot?: Snapshot } | undefined)?.snapshot
      if (optimistic && snap) for (const [key, data] of snap) qc.setQueryData(key, data)
      if (errorToast) toast.error(errorMessage(err))
      return onError?.(err, vars, ctx, ...more)
    },
  })
}
