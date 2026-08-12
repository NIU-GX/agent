import { API_BASE, apiGet, apiPostForm, authHeaders } from './http'

export type DocumentItem = {
  id: string
  version_id?: string
  filename: string
  status: string
  chunk_count: number
}

export async function listDocuments() {
  return apiGet<{ items: DocumentItem[] }>('/documents')
}

export async function uploadDocument(file: File) {
  const form = new FormData()
  form.append('file', file)
  return apiPostForm('/documents', form)
}

export async function publishMediaDocument(versionId: string) {
  const response = await fetch(`${API_BASE}/documents/${versionId}/publish`, {
    method: 'POST',
    headers: authHeaders(false),
  })
  if (!response.ok) throw new Error(`publish failed: ${await response.text()}`)
  return response.json() as Promise<{ version_id: string; status: string }>
}
