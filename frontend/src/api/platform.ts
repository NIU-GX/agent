import { apiGet, apiPostJson } from './http'

export type PlatformAgent = {
  agent_id: string
  name: string
  current_release_id?: string | null
  config?: Record<string, unknown>
  created_at?: string
}

export type PlatformRelease = {
  id: string
  agent_id: string
  version: string
  status: string
  gate: { passed?: boolean; [key: string]: unknown }
  rollout: { tenant_ids?: string[]; principal_ids?: string[]; percentage?: number }
  snapshot?: Record<string, unknown>
  created_at?: string
}

export type PlatformRun = {
  id: string
  principal_id: string
  agent_release_id: string
  status: string
  trigger_source: string
  created_at: string
  ended_at?: string | null
}

export type PlatformAction = {
  id: string
  run_id?: string | null
  capability_id: string
  status: string
  error_code?: string | null
  created_at: string
}

export async function fetchPlatformAgents() {
  return apiGet<{ items: PlatformAgent[] }>('/agents')
}

export type PlatformAgentOnboarding = {
  agent_id: string
  name: string
  version: string
  model: string
  system_prompt: string
  capability_allowlist: string[]
  knowledge_base_ids: string[]
  max_steps: number
  max_duration_seconds: number
  max_cost_usd: number
}

export async function onboardPlatformAgent(agent: PlatformAgentOnboarding) {
  return apiPostJson<{ agent: PlatformAgent; release: PlatformRelease }>('/agents/onboard', agent)
}

export async function fetchPlatformReleases(agentId?: string) {
  const suffix = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : ''
  return apiGet<{ items: PlatformRelease[] }>(`/releases${suffix}`)
}

export async function transitionPlatformRelease(id: string, status: string) {
  return apiPostJson<PlatformRelease>(
    `/releases/${encodeURIComponent(id)}/transition?status=${encodeURIComponent(status)}`,
    {},
  )
}

export async function updateReleaseRollout(id: string, rollout: PlatformRelease['rollout']) {
  return apiPostJson<PlatformRelease>(`/releases/${encodeURIComponent(id)}/rollout`, rollout)
}

export async function fetchPlatformRuns() {
  return apiGet<{ items: PlatformRun[] }>('/runs?limit=100')
}

export async function fetchPlatformActions() {
  return apiGet<{ items: PlatformAction[] }>('/actions?limit=100')
}

export async function fetchPlatformAudit() {
  return apiGet<{ items: Record<string, unknown>[] }>('/audit')
}

export async function fetchPlatformCapabilities() {
  return apiGet<{ items: Record<string, unknown>[] }>('/capabilities')
}

export async function fetchPlatformPolicies() {
  return apiGet<{ items: Record<string, unknown>[] }>('/policies')
}
