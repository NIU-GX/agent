import { API_BASE, apiGet, apiPostJson, authHeaders } from './http'

export async function runEval(kind: string) {
  return apiPostJson('/eval/runs', { kind })
}

export type EvalCase = {
  id: string
  tenant_id?: string
  kb_id?: string | null
  question: string
  source: string
  status: string
  top_score?: number
  reason?: string
  session_id?: string | null
  trace_id?: string | null
  run_id?: string | null
  golden_chunks?: string[]
  reviewed_by?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export async function listEvalCases(status = 'pending') {
  return apiGet<{ items: EvalCase[] }>(`/eval/cases?status=${encodeURIComponent(status)}`)
}

export async function approveEvalCase(caseId: string, goldenChunks: string[] = []) {
  return apiPostJson<{ recorded: boolean; case: EvalCase }>(
    `/eval/cases/${encodeURIComponent(caseId)}/approve`,
    { golden_chunks: goldenChunks },
  )
}

export async function rejectEvalCase(caseId: string) {
  return apiPostJson<{ recorded: boolean; case: EvalCase }>(
    `/eval/cases/${encodeURIComponent(caseId)}/reject`,
    {},
  )
}

export type DatasetRow = {
  question: string
  golden_doc_ids?: string[]
  golden_chunks?: string[]
  query_variants?: string[]
  provenance?: {
    source?: string
    trace_id?: string | null
    run_id?: string | null
    session_id?: string | null
    reviewed_by?: string | null
    candidate_id?: string
  }
}

/** 合并数据集为 JSONL 文本，解析为行数组。 */
export async function fetchDataset(): Promise<DatasetRow[]> {
  const resp = await fetch(`${API_BASE}/eval/dataset`, { headers: authHeaders(false) })
  if (!resp.ok) throw new Error(`/eval/dataset failed: ${resp.status}`)
  const text = await resp.text()
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      try {
        return JSON.parse(line) as DatasetRow
      } catch {
        return null
      }
    })
    .filter((row): row is DatasetRow => row !== null)
}
