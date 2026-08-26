import { API_BASE, apiGet, apiPostJson, authHeaders } from './http'

export async function runEval(kind: string, dataset?: string, datasetId?: string) {
  return apiPostJson('/eval/runs', {
    kind,
    ...(dataset ? { dataset } : {}),
    ...(datasetId ? { dataset_id: datasetId } : {}),
  })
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
  extra?: Record<string, unknown>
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

/* ================= 运行持久化与基线对比（B 段） ================= */

export type EvalRunDetail = {
  id?: string
  question?: string
  score?: number | null
  passed?: boolean | null
  latency_ms?: number | null
  output?: Record<string, unknown>
}

export type EvalRun = {
  id: string
  kind: string
  trigger: string
  dataset_ref: string
  dataset_fingerprint?: string
  metrics: Record<string, number>
  config?: Record<string, unknown>
  status?: string
  case_count: number
  detail_truncated?: boolean
  duration_ms?: number
  created_at?: string | null
  is_baseline?: boolean
  details?: EvalRunDetail[]
}

export async function listEvalRuns(kind = '', limit = 50) {
  const query = new URLSearchParams({ limit: String(limit) })
  if (kind) query.set('kind', kind)
  return apiGet<{ items: EvalRun[]; total: number }>(`/eval/runs?${query.toString()}`)
}

export async function getEvalRun(runId: string): Promise<EvalRun> {
  return apiGet<EvalRun>(`/eval/runs/${encodeURIComponent(runId)}`)
}

export async function markEvalBaseline(runId: string) {
  return apiPostJson<{ baseline: EvalRun }>(
    `/eval/runs/${encodeURIComponent(runId)}/baseline`,
    {},
  )
}

export type CompareReport = {
  base_id?: string
  target_id?: string
  kind?: string
  verdict: 'regressed' | 'passed'
  regressed_metrics: string[]
  tolerance?: number
  metric_deltas?: Record<string, number>
  case_pairs?: {
    matched: number
    unpaired_base: number
    unpaired_target: number
    degraded_count: number
    degraded: Array<{ question?: string; base?: { score?: number }; target?: { score?: number } }>
  }
}

export async function compareEvalRuns(base: string, target: string, tolerance = 0.02) {
  const query = new URLSearchParams({ base, target, tolerance: String(tolerance) })
  return apiGet<CompareReport>(`/eval/runs/compare?${query.toString()}`)
}

/* ================= 数据集实体治理（C 段） ================= */

export type DatasetEntity = {
  id: string
  name: string
  description?: string
  tags: string[]
  latest_version: number
  case_count: number
  resolved_count: number
  created_at?: string | null
  updated_at?: string | null
}

export async function listDatasetEntities() {
  return apiGet<{ items: DatasetEntity[] }>('/eval/datasets')
}

export async function importDatasetEntity(name: string, file: string, tags: string[] = []) {
  return apiPostJson<{ created: boolean; cases_added: number; dataset: DatasetEntity }>(
    '/eval/datasets/import',
    { name, file, tags },
  )
}

export type DatasetCaseRow = DatasetRow & {
  id?: string
  version?: number
  resolved?: boolean
  enabled?: boolean
}

export async function listDatasetCases(datasetId: string, limit = 500) {
  return apiGet<{ items: DatasetCaseRow[] }>(
    `/eval/datasets/${encodeURIComponent(datasetId)}/cases?limit=${limit}`,
  )
}

export async function syncFeedbackCases(datasetId: string) {
  return apiPostJson<{ candidates: number; added: number; dataset: DatasetEntity }>(
    `/eval/datasets/${encodeURIComponent(datasetId)}/sync_feedback`,
    {},
  )
}

export async function resolveDatasetAnchors(datasetId: string, kbIds: string[] = [], limit = 20) {
  return apiPostJson<{
    scanned: number
    resolved: number
    ambiguous: number
    missed: number
    dataset: DatasetEntity
  }>(`/eval/datasets/${encodeURIComponent(datasetId)}/resolve`, { kb_ids: kbIds, limit })
}
