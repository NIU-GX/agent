import { API_BASE, authHeaders } from './http'

export type VoiceOptions = { default_voice: string; voices: string[] }

export async function getVoiceOptions(): Promise<VoiceOptions> {
  const response = await fetch(`${API_BASE}/voice/options`, { headers: authHeaders(false) })
  if (!response.ok) throw new Error(`voice options failed: ${response.status}`)
  return response.json() as Promise<VoiceOptions>
}

export async function transcribeAudio(
  file: Blob,
  filename: string,
  sessionId?: string | null,
  signal?: AbortSignal,
): Promise<{ text: string }> {
  const form = new FormData()
  form.append('file', file, filename)
  if (sessionId) form.append('session_id', sessionId)
  const response = await fetch(`${API_BASE}/voice/transcriptions`, {
    method: 'POST',
    headers: authHeaders(false),
    body: form,
    signal,
  })
  if (!response.ok) throw new Error(`transcription failed: ${await response.text()}`)
  return response.json() as Promise<{ text: string }>
}

export async function synthesizeSpeech(text: string, voice?: string): Promise<Blob> {
  const response = await fetch(`${API_BASE}/voice/synthesis`, { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ text, voice }) })
  if (!response.ok) throw new Error(`speech synthesis failed: ${await response.text()}`)
  return response.blob()
}
