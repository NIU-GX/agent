/**
 * 对话页多轮状态模型：有序消息数组 + SSE 事件按角色归约。
 * 取代旧的 lastQuestion/answer 单槽位；历史恢复走服务端消息 API。
 */
import { ref } from 'vue'
import {
  listSessionMessages,
  resumeChat,
  streamChat,
  type ChatEvent,
} from '../api/chat'

export type MessageStatus = 'streaming' | 'done' | 'interrupted'

export type ChatMessage = {
  id: string
  role: 'user' | 'assistant'
  content: string
  status: MessageStatus
  runId?: string | null
  traceId?: string | null
  langfuseUrl?: string | null
}

export type ActivityItem = { kind: string; summary: string; href?: string }

export type SendOptions = {
  strategy: string
  enableRag?: boolean | null
  skills?: string[]
  knowledgeBaseIds?: string[]
}

let seq = 0
function nextId(role: string) {
  seq += 1
  return `${role}-${Date.now()}-${seq}`
}

export const messages = ref<ChatMessage[]>([])
export const activity = ref<ActivityItem[]>([])
export const pendingHitl = ref<Record<string, unknown> | null>(null)
export const loading = ref(false)
export const sessionId = ref<string | null>(null)
export const langfuseUrl = ref<string | null>(null)

/** 本轮正在流式生成的 assistant 消息（供视图聚焦渲染）。 */
export function streamingMessage(): ChatMessage | null {
  return messages.value.find((item) => item.status === 'streaming') ?? null
}

const labels: Record<string, string> = {
  strategy: '策略',
  intent: '路由',
  thought: '思考',
  plan: '计划',
  hitl: '确认',
  tool_start: '工具',
  tool_end: '完成',
  skill_start: '技能',
  skill_end: '技能',
  agent_start: '智能体',
  agent_end: '智能体',
  citation: '引用',
  trace: '追踪',
  error: '错误',
}

export function labelOf(kind: string) {
  return labels[kind] || kind
}

function summarize(kind: string, data: Record<string, unknown> | string): string {
  if (typeof data === 'string') return data
  if (kind === 'strategy') return String(data.strategy || JSON.stringify(data))
  if (kind === 'intent') {
    const rag = data.enable_rag ? 'RAG开' : 'RAG关'
    const web = data.enable_web_search ? '联网开' : '联网关'
    const strat = data.strategy ? String(data.strategy) : ''
    const reason = data.reason ? String(data.reason) : ''
    const skills = Array.isArray(data.skills) ? data.skills.join(',') : ''
    return [rag, web, strat, skills, reason].filter(Boolean).join(' · ')
  }
  if (kind === 'thought') return String(data.text || '')
  if (kind === 'plan') {
    const steps = data.steps
    return Array.isArray(steps) ? steps.join(' → ') : JSON.stringify(data)
  }
  if (kind === 'agent_start' || kind === 'agent_end') {
    const agent = data.agent ? String(data.agent) : ''
    const task = data.task ? String(data.task) : ''
    const ok = data.ok === false ? '失败' : data.ok === true ? '完成' : '开始'
    return [agent, ok, task].filter(Boolean).join(' · ')
  }
  if (kind === 'tool_start' || kind === 'tool_end' || kind === 'skill_start' || kind === 'skill_end') {
    const name = data.name ? String(data.name) : ''
    const ok = data.ok === false ? '失败' : data.ok === true ? '成功' : ''
    const agent = data.agent ? String(data.agent) : ''
    return [agent, name, ok].filter(Boolean).join(' · ') || JSON.stringify(data)
  }
  if (kind === 'citation') {
    const citations = data.citations
    const n = Array.isArray(citations) ? citations.length : 0
    return n ? `${n} 条引用` : '引用'
  }
  if (kind === 'error') return String(data.message || data)
  return JSON.stringify(data)
}

function rememberTrace(data: Record<string, unknown>) {
  const url = data.langfuse_url
  if (typeof url === 'string' && url) langfuseUrl.value = url
}

function handleEvent(ev: ChatEvent) {
  const data = ev.data || {}
  const current = streamingMessage()
  if (ev.type === 'intent') {
    activity.value.push({ kind: 'intent', summary: summarize('intent', data) })
  } else if (ev.type === 'strategy') {
    sessionId.value = String(data.session_id || sessionId.value || '')
    rememberTrace(data)
    activity.value.push({ kind: 'strategy', summary: summarize('strategy', data) })
    if (langfuseUrl.value) {
      activity.value.push({
        kind: 'trace',
        summary: '打开 Langfuse Trace',
        href: langfuseUrl.value,
      })
    }
  } else if (ev.type === 'thought') {
    activity.value.push({ kind: 'thought', summary: summarize('thought', data) })
  } else if (ev.type === 'plan') {
    activity.value.push({ kind: 'plan', summary: summarize('plan', data) })
  } else if (ev.type === 'agent_start' || ev.type === 'agent_end') {
    activity.value.push({ kind: ev.type, summary: summarize(ev.type, data) })
  } else if (ev.type === 'hitl') {
    pendingHitl.value = data
    sessionId.value = String(data.session_id || sessionId.value || '')
    rememberTrace(data)
    activity.value.push({ kind: 'hitl', summary: '等待人工确认' })
  } else if (
    ev.type === 'tool_start' ||
    ev.type === 'tool_end' ||
    ev.type === 'skill_start' ||
    ev.type === 'skill_end'
  ) {
    activity.value.push({ kind: ev.type, summary: summarize(ev.type, data) })
  } else if (ev.type === 'citation') {
    activity.value.push({ kind: 'citation', summary: summarize('citation', data) })
  } else if (ev.type === 'token') {
    if (current) current.content += String(data.text || '')
  } else if (ev.type === 'final') {
    pendingHitl.value = null
    if (current) {
      current.content = String(data.answer ?? current.content)
      current.status = 'done'
      current.runId = (data.run_id as string) || current.runId || null
      current.traceId = (data.trace_id as string) || current.traceId || null
      current.langfuseUrl = langfuseUrl.value
    }
    if (data.session_id) sessionId.value = String(data.session_id)
    rememberTrace(data)
  } else if (ev.type === 'error') {
    rememberTrace(data)
    activity.value.push({ kind: 'error', summary: summarize('error', data) })
    if (current) current.status = 'interrupted'
  }
}

function failCurrentStream(summary: string) {
  const current = streamingMessage()
  if (current) current.status = 'interrupted'
  activity.value.push({ kind: 'error', summary })
}

export function resetConversation() {
  sessionId.value = null
  langfuseUrl.value = null
  messages.value = []
  activity.value = []
  pendingHitl.value = null
}

/** 从服务端恢复整个会话的多轮消息。 */
export async function loadSession(id: string) {
  resetConversation()
  sessionId.value = id
  try {
    const items = await listSessionMessages(id)
    messages.value = items.map((item) => ({
      id: item.id,
      role: item.role,
      content: item.content,
      status: 'done' as MessageStatus,
      runId: item.run_id,
      traceId: item.trace_id,
    }))
  } catch (error) {
    failCurrentStream(`会话恢复失败：${String(error)}`)
  }
}

export async function send(text: string, opts: SendOptions) {
  if (loading.value) return
  loading.value = true
  activity.value = []
  pendingHitl.value = null
  langfuseUrl.value = null
  messages.value.push({
    id: nextId('user'),
    role: 'user',
    content: text,
    status: 'done',
  })
  messages.value.push({
    id: nextId('assistant'),
    role: 'assistant',
    content: '',
    status: 'streaming',
  })
  try {
    await streamChat(
      {
        message: text,
        strategy: opts.strategy,
        enable_rag: opts.enableRag ?? undefined,
        session_id: sessionId.value || undefined,
        skills: opts.skills || [],
        knowledge_base_ids: opts.knowledgeBaseIds,
      },
      handleEvent,
    )
    // 流正常结束但没收到 final（如连接中断）：保留已生成内容并标记中断
    const current = streamingMessage()
    if (current) current.status = 'interrupted'
  } catch (error) {
    failCurrentStream(String(error))
  } finally {
    loading.value = false
  }
}

export async function resume(
  approved: boolean,
  opts: { strategy?: string; message: string; enableRag?: boolean | null; planSteps?: string[] },
) {
  if (!sessionId.value || loading.value) return
  loading.value = true
  messages.value.push({
    id: nextId('assistant'),
    role: 'assistant',
    content: '',
    status: 'streaming',
  })
  try {
    await resumeChat(
      {
        session_id: sessionId.value,
        strategy: opts.strategy || 'plan_execute',
        approved,
        message: opts.message,
        enable_rag: opts.enableRag ?? undefined,
        plan_steps: opts.planSteps?.length ? opts.planSteps : undefined,
      },
      handleEvent,
    )
    const current = streamingMessage()
    if (current) current.status = 'interrupted'
  } catch (error) {
    failCurrentStream(String(error))
  } finally {
    loading.value = false
  }
}

export function planSteps(): string[] {
  const steps = pendingHitl.value?.plan_steps
  return Array.isArray(steps) ? (steps as string[]) : []
}
