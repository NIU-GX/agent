import { API_BASE, apiDeleteJson, apiGet, apiPostForm, apiPostJson, apiPutJson, authHeaders } from './http'

/* ---------------- 知识库 ---------------- */

export type KnowledgeBaseItem = {
  id: string
  name: string
  media_publish_mode?: string
  document_count?: number
  /** 处于非终态（索引中）的文档数 */
  processing?: number
  /** 全部源文件字节和（parse 阶段计一次） */
  total_bytes?: number
  created_at?: string | null
  updated_at?: string | null
}

export async function listKnowledgeBases() {
  return apiGet<{ items: KnowledgeBaseItem[] }>('/knowledge-bases')
}

export async function createKnowledgeBase(name: string, mediaPublishMode = 'auto') {
  return apiPostJson<KnowledgeBaseItem>('/knowledge-bases', {
    name,
    media_publish_mode: mediaPublishMode,
  })
}

export async function updateKnowledgeBase(kbId: string, name: string, mediaPublishMode = 'auto') {
  return apiPutJson<KnowledgeBaseItem>(`/knowledge-bases/${encodeURIComponent(kbId)}`, {
    name,
    media_publish_mode: mediaPublishMode,
  })
}

export async function archiveKnowledgeBase(kbId: string) {
  const resp = await fetch(`${API_BASE}/knowledge-bases/${encodeURIComponent(kbId)}`, {
    method: 'DELETE',
    headers: authHeaders(false),
  })
  if (!resp.ok) throw new Error(`archive kb failed: ${resp.status}`)
}

/* ---------------- 文档 ---------------- */

export type DocumentItem = {
  id: string
  version_id?: string
  kb_id: string
  filename: string
  status: string
  chunk_count: number
  error_message?: string | null
  created_at?: string | null
  job_id?: string | null
  failed_stage?: string | null
  error_code?: string | null
}

export async function listDocuments(kbId?: string) {
  const query = kbId ? `?kb_id=${encodeURIComponent(kbId)}` : ''
  return apiGet<{ items: DocumentItem[] }>(`/documents${query}`)
}

export async function uploadDocumentToKb(kbId: string, file: File) {
  const form = new FormData()
  form.append('file', file)
  return apiPostForm<DocumentItem>(
    `/knowledge-bases/${encodeURIComponent(kbId)}/documents`,
    form,
  )
}

/** @deprecated 迁移期兼容：写入 legacy KB。 */
export async function uploadDocument(file: File) {
  const form = new FormData()
  form.append('file', file)
  return apiPostForm('/documents', form)
}

export async function deleteDocument(versionId: string) {
  return apiDeleteJson<{ deleted: boolean; version_id: string }>(
    `/documents/${encodeURIComponent(versionId)}`,
  )
}

export async function publishMediaDocument(versionId: string) {
  const response = await fetch(`${API_BASE}/documents/${encodeURIComponent(versionId)}/publish`, {
    method: 'POST',
    headers: authHeaders(false),
  })
  if (!response.ok) throw new Error(`publish failed: ${await response.text()}`)
  return response.json() as Promise<{ version_id: string; status: string }>
}

/* ---------------- 入库血缘 ---------------- */

export type LineageStage = {
  job_id: string
  stage: string
  status: string
  attempt: number
  payload_ref: string | null
  prev_payload_ref: string | null
  content_hash: string | null
  stats: Record<string, unknown>
  duration_ms: number | null
  error_code: string | null
  updated_at: string | null
}

export async function getDocumentLineage(versionId: string) {
  return apiGet<{ version_id: string; stages: LineageStage[] }>(
    `/documents/versions/${encodeURIComponent(versionId)}/lineage`,
  )
}
