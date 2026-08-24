import { apiGet } from './http'

export type UsageSummary = {
  calls: number
  total_tokens: number
  cost_usd: number
}

export type UsageRecordItem = {
  model: string
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cost_usd: number
  request_id?: string | null
  created_at?: string | null
}

export type UsageResponse = {
  summary: UsageSummary
  recent: UsageRecordItem[]
}

export async function fetchUsage(limit = 200) {
  return apiGet<UsageResponse>(`/metrics/usage?limit=${limit}`)
}
