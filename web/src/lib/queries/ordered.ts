import type { QueryClient, QueryKey } from '@tanstack/react-query'

/**
 * Options for a mutation whose requests are choices one after the other on the same cached value (a toggle, a profile
 * field): they go to the server one at a time, in the order they were made, and every choice shows at once. A late
 * answer, or an old failure, never writes over a newer choice: the cache is read again from the server only when the
 * last request has settled (nothing is rolled back from a snapshot that predates the newer choices).
 */
export function orderedOptions<TVars, TData>(qc: QueryClient, id: string, key: QueryKey, patch: (vars: TVars) => (old: TData) => TData) {
  return {
    mutationKey: [id],
    scope: { id },

    onMutate: async (vars: TVars) => {
      await qc.cancelQueries({ queryKey: key })
      qc.setQueryData<TData>(key, (old) => (old === undefined ? old : patch(vars)(old)))
    },
    // this request is still counted as running here: it is the last one when it is alone
    onSettled: () => {
      if (qc.isMutating({ mutationKey: [id] }) <= 1) void qc.invalidateQueries({ queryKey: key })
    },
  }
}
