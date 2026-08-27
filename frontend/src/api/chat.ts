/**
 * 后端 SSE 对话 / HITL 恢复 / 会话历史。
 */
import { API_BASE, apiDeleteJson, apiGet, apiPatchJson, apiPostJson, authHeaders } from './http'

/** 业务侧 run 指针；完整轨迹见 langfuse_url。 */
export type AgentRunPointer = {
  run_id: string
  session_id: string
  trace_id?: string | null
  langfuse_url?: string | null
  strategy?: string | null
  status: string
  tenant_id?: string | null
  created_at?: string | null
  updated_at?: string | null
}

/**
 * SSE 事件模型 v2：按运行生命周期语义建模。
 * tool_call / tool_result 以 call_id（LLM 返回的 tool_call id）关联，
 * 并行执行下事件允许交错，消费端凭 call_id 配对。
 */
export type ChatEventType =
  | 'run_started'
  | 'thought'
  | 'plan'
  | 'tool_call'
  | 'tool_result'
  | 'agent_started'
  | 'agent_finished'
  | 'citation'
  | 'message_delta'
  | 'context_compacted'
  | 'run_finished'
  | 'run_failed'
  | 'hitl_required'

export type RoutingInfo = {
  enable_rag?: boolean
  enable_web_search?: boolean
  strategy?: string
  skills?: string[]
  agents?: string[]
  reason?: string
}

export type RunStartedData = {
  run_id: string
  session_id: string
  thread_id?: string
  strategy: string
  routing?: RoutingInfo
  activated_skills?: string[]
  trace_id?: string
  langfuse_url?: string
}

export type ToolCallEventData = {
  call_id: string
  name: string
  arguments?: Record<string, unknown>
}

export type ToolResultEventData = {
  call_id: string
  name: string
  ok: boolean
  error_code?: string
}

export type AgentEventData = {
  agent: string
  goal?: string
  ok?: boolean
}

export type UsageSummary = {
  prompt_tokens: number
  completion_tokens: number
  steps: number
  compactions: number
}

export type RunFinishedData = {
  status: string
  answer: string
  citations: Array<Record<string, unknown>>
  plan_steps: string[]
  usage?: UsageSummary
  run_id: string
  session_id?: string
  trace_id?: string
  langfuse_url?: string
}

export type RunFailedData = {
  message: string
  run_id: string
  session_id?: string
  trace_id?: string
}

export type CompactionEventData = {
  before: number
  after: number
  dropped_messages: number
}

export type HitlRequiredData = {
  kind: string
  payload: Record<string, unknown>
  session_id?: string
  run_id: string
  trace_id?: string
  langfuse_url?: string
}

export type ChatEvent = {
  type: ChatEventType | string
  data: Record<string, unknown>
}

async function readSse(
  resp: Response,
  onEvent: (ev: ChatEvent) => void,
) {
  if (!resp.ok) {
    let detail = ''
    try {
      const body = await resp.json() as { detail?: unknown }
      detail = typeof body.detail === 'string' ? body.detail : ''
    } catch {
      // Keep the status-only fallback for non-JSON infrastructure errors.
    }
    throw new Error(detail || `chat failed: ${resp.status}`)
  }
  if (!resp.body) {
    throw new Error('chat failed: empty response')
  }
  const reader = resp.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const parts = buffer.split('\n\n')
    buffer = parts.pop() || ''
    for (const part of parts) {
      const lines = part.split('\n')
      let eventType = 'message'
      let dataLine = ''
      for (const line of lines) {
        if (line.startsWith('event:')) eventType = line.slice(6).trim()
        if (line.startsWith('data:')) dataLine = line.slice(5).trim()
      }
      if (!dataLine) continue
      const payload = JSON.parse(dataLine) as ChatEvent
      onEvent({ type: eventType || payload.type, data: payload.data || {} })
    }
  }
}

export async function streamChat(
  body: {
    message: string
    agent_id?: string
    strategy: string
    enable_rag?: boolean | null
    session_id?: string
    skills?: string[]
    knowledge_base_ids?: string[]
  },
  onEvent: (ev: ChatEvent) => void,
  signal?: AbortSignal,
) {
  const payload: Record<string, unknown> = {
    message: body.message,
    strategy: body.strategy,
    skills: body.skills,
  }
  if (body.session_id) payload.session_id = body.session_id
  if (body.agent_id) payload.agent_id = body.agent_id
  if (body.enable_rag !== undefined) payload.enable_rag = body.enable_rag
  if (body.knowledge_base_ids?.length) payload.knowledge_base_ids = body.knowledge_base_ids
  const resp = await fetch(`${API_BASE}/chat/stream`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify(payload),
    signal,
  })
  await readSse(resp, onEvent)
}

export async function listChatRuns(sessionId: string, limit = 50): Promise<AgentRunPointer[]> {
  const qs = new URLSearchParams({
    session_id: sessionId,
    limit: String(limit),
  })
  const resp = await fetch(`${API_BASE}/chat/runs?${qs}`, {
    headers: authHeaders(false),
  })
  if (!resp.ok) throw new Error(`list runs failed: ${resp.status}`)
  return (await resp.json()) as AgentRunPointer[]
}

export async function resumeChat(
  body: {
    session_id: string
    agent_id?: string
    strategy?: string
    approved: boolean
    plan_steps?: string[]
    message?: string
    enable_rag?: boolean | null
  },
  onEvent: (ev: ChatEvent) => void,
  signal?: AbortSignal,
) {
  const resp = await fetch(`${API_BASE}/chat/resume`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify(body),
    signal,
  })
  await readSse(resp, onEvent)
}

/* ---------------- 会话历史（服务端事实源） ---------------- */

export type ChatSessionSummary = {
  id: string
  title: string
  created_at: string | null
  updated_at: string | null
}

export type ChatMessageRecord = {
  id: string
  session_id: string
  role: 'user' | 'assistant'
  content: string
  run_id: string | null
  trace_id: string | null
  created_at: string | null
}

export async function listChatSessions(limit = 100): Promise<ChatSessionSummary[]> {
  const res = await apiGet<{ items: ChatSessionSummary[] }>(`/chat/sessions?limit=${limit}`)
  return res.items || []
}

export async function listSessionMessages(sessionId: string): Promise<ChatMessageRecord[]> {
  const res = await apiGet<{ items: ChatMessageRecord[] }>(
    `/chat/sessions/${encodeURIComponent(sessionId)}/messages`,
  )
  return res.items || []
}

export async function renameChatSession(sessionId: string, title: string) {
  return apiPatchJson<ChatSessionSummary>(`/chat/sessions/${encodeURIComponent(sessionId)}`, {
    title,
  })
}

export async function deleteChatSession(sessionId: string) {
  return apiDeleteJson(`/chat/sessions/${encodeURIComponent(sessionId)}`)
}

export async function sendChatFeedback(body: {
  question: string
  verdict: 'up' | 'down'
  reason?: string
  kb_id?: string | null
  session_id?: string | null
  trace_id?: string | null
  run_id?: string | null
}) {
  return apiPostJson<{ recorded: boolean; candidate?: unknown }>('/chat/feedback', body)
}
