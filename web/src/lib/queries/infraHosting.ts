import { useQuery } from '@tanstack/react-query'
import { api, isApiError, seg } from '../api'
import { useMut } from './util'

// The hosting panel of Infra (server/maxxing/infra/hosting.py, backups.py, jobs.py): create, change, back up and
// remove what runs on this server. Long actions answer a job id; useInfraJob follows it until it ends.

export type CatalogApp = { id: string; name: string; category: string; summary: string; web: string; needs_host: boolean; mem: string | null; login: string | null }
export type InfraJobStatus = 'running' | 'done' | 'failed' | 'interrupted'
export type InfraJob = {
  id: string
  kind: string
  title: string
  target: string
  status: InfraJobStatus
  error: string | null
  started: number
  ended: number | null
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  result: any
  log?: string[]
}
export type InfraHosting = {
  catalog: CatalogApp[]
  harness_host: string | null
  path_sites: boolean
  sites_root: string
  installed: { docker: boolean; postgres: boolean; garage: boolean }
  remote: string | null
  remotes: string[]
  jobs: InfraJob[]
}
export type JobStart = { job: string; status: InfraJobStatus; title: string }
export type CreateKind = 'site' | 'app' | 'database' | 'bucket'
export type CreateSpec = {
  kind: CreateKind
  name?: string
  project?: string
  host?: string
  dns?: boolean
  source?: 'empty' | 'folder' | 'port' | 'git'
  dir?: string
  port?: number
  repo?: string
  branch?: string
  build?: string
  output?: string
  catalog?: string
  compose?: string
  engine?: 'postgres' | 'sqlite'
  path?: string
  public?: boolean
}
export type BackupFile = { name: string; size: number; at: number }
export type BackupList = {
  id: string
  kind: 'pg' | 'sqlite' | 'site' | 'app'
  last: { ok: boolean; at: number; file: string | null; size: number | null; error: string | null } | null
  nightly: boolean
  remote: string | null
  files: BackupFile[]
}
export type Removable = { kind: string; name: string; backup: boolean; data: string | null; forget?: boolean }

const all = ['infra'] as const

export function useInfraHosting(on = true) {
  return useQuery({ queryKey: ['infra', 'hosting'], queryFn: () => api.get<InfraHosting>('/api/infra/hosting'), enabled: on, staleTime: 15_000 })
}
export function useInfraCreate() {
  return useMut((b: CreateSpec) => api.post<JobStart>('/api/infra/hosting/create', b), { invalidate: [['infra', 'hosting']], errorToast: false })
}
/** The server no longer knows this job (it keeps the last 50): nothing more to follow. */
export const jobIsGone = (e: unknown) => isApiError(e) && e.status === 404
/** One job, polled every second while it runs; the snapshot and the lists are refetched when it ends. A 404 ends the
 *  following even when a running state is cached; a network error or a 5xx keeps it going. */
export function useInfraJob(id: string | null) {
  return useQuery({
    queryKey: ['infra', 'job', id],
    queryFn: () => api.get<InfraJob>(`/api/infra/jobs/${seg(id || '')}`),
    enabled: !!id,
    retry: (n, e) => !jobIsGone(e) && n < 3,
    refetchInterval: (q) => (jobIsGone(q.state.error) ? false : !q.state.data || q.state.data.status === 'running' ? 1000 : false),
  })
}
export function useInfraJobs(target: string | null) {
  return useQuery({
    queryKey: ['infra', 'jobs', target],
    queryFn: () => api.get<{ jobs: InfraJob[] }>('/api/infra/jobs', target ? { target } : undefined),
    enabled: target !== null,
    staleTime: 5000,
  })
}
export function useInfraRemovable(id: string | null) {
  return useQuery({
    queryKey: ['infra', 'removable', id],
    queryFn: () => api.get<Removable>('/api/infra/resource/removable', { id: id || '' }),
    enabled: !!id,
    retry: false,
  })
}
export function useInfraRemove() {
  return useMut((b: { id: string; confirm: string; purge: boolean }) => api.post<JobStart>('/api/infra/resource/remove', b))
}
export function useInfraBackups(id: string | null) {
  return useQuery({
    queryKey: ['infra', 'backups', id],
    queryFn: () => api.get<BackupList>('/api/infra/backups', { id: id || '' }),
    enabled: !!id,
    retry: false,
  })
}
export function useInfraBackupRun() {
  return useMut((b: { id: string }) => api.post<JobStart>('/api/infra/backups/run', b))
}
export function useInfraRestore() {
  return useMut((b: { id: string; file: string; confirm: string }) => api.post<JobStart>('/api/infra/backups/restore', b))
}
export function useInfraNightly() {
  return useMut((b: { id: string; on: boolean }) => api.post('/api/infra/backups/nightly', b), { invalidate: [['infra', 'backups']] })
}
export function useInfraRemote() {
  return useMut((b: { name: string }) => api.put<{ remote: string | null }>('/api/infra/backups/remote', b), { invalidate: [['infra', 'hosting'], ['infra', 'backups']] })
}
export function useInfraRemoteTest() {
  return useMut((b: { name: string }) => api.post<{ ok: boolean; key: string }>('/api/infra/backups/remote/test', b))
}
export function useSiteDeploy() {
  return useMut((b: { id: string }) => api.post<JobStart>('/api/infra/sites/deploy', b))
}
export function useSiteGit() {
  return useMut((b: { id: string; branch?: string; build?: string }) => api.put('/api/infra/sites/git', b), { invalidate: [all] })
}
export function useSiteAutodeploy() {
  return useMut((b: { id: string; on: boolean }) => api.post<{ hook: string | null; url?: string; secret?: string | null }>('/api/infra/sites/autodeploy', b), {
    invalidate: [all],
  })
}
export function useAppEnv(name: string | null) {
  return useQuery({
    queryKey: ['infra', 'app', name, 'env'],
    queryFn: () => api.get<{ name: string; env: { key: string; value: string }[]; secrets: string[] }>(`/api/infra/apps/${seg(name || '')}/env`),
    enabled: !!name,
  })
}
export function useAppEnvSave() {
  return useMut(({ name, env }: { name: string; env: Record<string, string> }) => api.put<JobStart>(`/api/infra/apps/${seg(name)}/env`, { env }))
}
export function useAppUpdate() {
  return useMut(({ name }: { name: string }) => api.post<JobStart>(`/api/infra/apps/${seg(name)}/update`, {}))
}
export function useUnitLogs(unit: string, on: boolean) {
  return useQuery({
    queryKey: ['infra', 'unit', unit, 'logs'],
    queryFn: () => api.get<{ logs: string }>(`/api/infra/units/${seg(unit)}/logs`, { tail: 300 }),
    enabled: on,
    refetchInterval: on ? 5000 : false,
  })
}
export function useUnitRestart() {
  return useMut((b: { unit: string }) => api.post<{ unit: string; active: string }>(`/api/infra/units/${seg(b.unit)}/restart`, {}), { invalidate: [all] })
}
