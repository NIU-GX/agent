/**
 * 对话页多轮状态模型：有序消息数组 + SSE v2 事件归约。
 * - run_started 建立本轮路由信息；message_delta 追加回答
 * - tool_call/tool_result 按 call_id 配对生成过程条目（并行执行下事件交错也不错配）
 * - run_finished/run_failed 写终态；hitl_required 进入中断确认态；context_compacted 计入过程
 * 历史恢复走服务端消息 API。
 */
import { ref } from 'vue'
import {
  listSessionMessages,
  resumeChat,
  streamChat,
  type ChatEvent,
  type RunStartedData,
  type ToolCallEventData,
  type ToolResultEventData,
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
  errorMessage?: string | null
}

export type ToolState = 'running' | 'ok' | 'failed'

/** 工具过程条目：按 call_id 配对 tool_call / tool_result */
export type ToolActivity = {
  kind: 'tool'
  callId: string
  name: string
  arguments: string
  state: ToolState
  errorCode?: string
}

/** 子代理条目：对应 spawn_subagent 调用 */
export type AgentActivity = {
  kind: 'agent'
  name: string
  goal: string
  state: ToolState
}

export type InfoActivity = {
  kind: 'route' | 'thought' | 'plan' | 'citation' | 'compaction' | 'hitl' | 'error'
  summary: string
  href?: string
}

export type ActivityItem = ToolActivity | AgentActivity | InfoActivity

export type SendOptions = {
  agentId?: string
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

/** 中断确认态载荷（计划审批 / 工具权限共用同一通道） */
export type HitlState = {
  kind?: string
  payload?: Record<string, unknown>
  plan_steps?: string[]
  session_id?: string
  run_id?: string
  trace_id?: string
  langfuse_url?: string
}

export const messages = ref<ChatMessage[]>([])
export const activity = ref<ActivityItem[]>([])
export const pendingHitl = ref<HitlState | null>(null)
export const loading = ref(false)
export const sessionId = ref<string | null>(null)
export const langfuseUrl = ref<string | null>(null)

/** 本轮正在流式生成的 assistant 消息（供视图聚焦渲染）。 */
export function streamingMessage(): ChatMessage | null {
  return messages.value.find((item) => item.status === 'streaming') ?? null
}

const labels: Record<string, string> = {
  route: '路由',
  thought: '思考',
  plan: '计划',
  hitl: '确认',
  tool: '工具',
  agent: '子代理',
  citation: '引用',
  compaction: '压缩',
  error: '错误',
}

export function labelOf(item: ActivityItem | { kind: string }): string {
  return labels[item.kind] || item.kind
}

function summarizeRoute(data: RunStartedData): string {
  const routing = data.routing || {}
  const rag = routing.enable_rag ? 'RAG开' : 'RAG关'
  const web = routing.enable_web_search ? '联网开' : '联网关'
  const skills = data.activated_skills?.length
    ? `技能:${data.activated_skills.join(',')}`
    : ''
  return [data.strategy || routing.strategy, rag, web, skills, routing.reason]
    .filter(Boolean)
    .join(' · ')
}

function truncateArgs(args: unknown): string {
  if (args === undefined || args === null) return ''
  try {
    const text = JSON.stringify(args)
    return text.length > 160 ? `${text.slice(0, 160)}…` : text
  } catch {
    return String(args)
  }
}

function rememberTrace(data: Record<string, unknown>) {
  const url = data.langfuse_url
  if (typeof url === 'string' && url) langfuseUrl.value = url
}

/** 按 call_id 找工具条目（tool_call/tool_result 配对） */
function toolItemByCallId(callId: string): ToolActivity | undefined {
  return activity.value.find(
    (item): item is ToolActivity => item.kind === 'tool' && item.callId === callId,
  )
}

/** 最近一个同名且仍在运行的子代理条目（agent_started/agent_finished 配对） */
function runningAgentItem(name: string): AgentActivity | undefined {
  for (let i = activity.value.length - 1; i >= 0; i -= 1) {
    const item = activity.value[i]
    if (item.kind === 'agent' && item.name === name && item.state === 'running') return item
  }
  return undefined
}

function handleEvent(ev: ChatEvent) {
  const data = ev.data || {}
  const current = streamingMessage()
  switch (ev.type) {
    case 'run_started': {
      const started = data as RunStartedData
      sessionId.value = started.session_id || sessionId.value || ''
      rememberTrace(data)
      activity.value.push({ kind: 'route', summary: summarizeRoute(started) })
      break
    }
    case 'thought': {
      activity.value.push({ kind: 'thought', summary: String(data.text || '') })
      break
    }
    case 'plan': {
      const steps = Array.isArray(data.steps) ? (data.steps as string[]) : []
      activity.value.push({
        kind: 'plan',
        summary: steps.length ? steps.map((s, i) => `${i + 1}. ${s}`).join('；') : JSON.stringify(data),
      })
      break
    }
    case 'tool_call': {
      const call = data as ToolCallEventData
      if (!call.call_id) break
      const existing = toolItemByCallId(call.call_id)
      if (existing) {
        existing.state = 'running'
        existing.name = call.name || existing.name
      } else {
        activity.value.push({
          kind: 'tool',
          callId: call.call_id,
          name: call.name || '',
          arguments: truncateArgs(call.arguments),
          state: 'running',
        })
      }
      break
    }
    case 'tool_result': {
      const result = data as ToolResultEventData
      if (!result.call_id) break
      const item = toolItemByCallId(result.call_id)
      if (item) {
        item.state = result.ok ? 'ok' : 'failed'
        item.errorCode = result.error_code
      } else {
        // 孤儿结果防御：直接落一条已完成条目
        activity.value.push({
          kind: 'tool',
          callId: result.call_id,
          name: result.name || '',
          arguments: '',
          state: result.ok ? 'ok' : 'failed',
          errorCode: result.error_code,
        })
      }
      break
    }
    case 'agent_started': {
      activity.value.push({
        kind: 'agent',
        name: String(data.agent || 'subagent'),
        goal: String(data.goal || ''),
        state: 'running',
      })
      break
    }
    case 'agent_finished': {
      const item = runningAgentItem(String(data.agent || 'subagent'))
      const ok = data.ok !== false
      if (item) item.state = ok ? 'ok' : 'failed'
      else
        activity.value.push({
          kind: 'agent',
          name: String(data.agent || 'subagent'),
          goal: '',
          state: ok ? 'ok' : 'failed',
        })
      break
    }
    case 'citation': {
      const n = Array.isArray(data.citations) ? data.citations.length : 0
      if (n) activity.value.push({ kind: 'citation', summary: `${n} 条引用` })
      break
    }
    case 'context_compacted': {
      const before = Number(data.before ?? 0)
      const after = Number(data.after ?? 0)
      const dropped = Number(data.dropped_messages ?? 0)
      activity.value.push({
        kind: 'compaction',
        summary: `上下文压缩：${before} → ${after} tokens，折叠 ${dropped} 条早期消息`,
      })
      break
    }
    case 'message_delta': {
      if (current) current.content += String(data.text || '')
      break
    }
    case 'run_finished': {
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
      break
    }
    case 'run_failed': {
      rememberTrace(data)
      const errorMessage = String(data.message || '模型服务暂时不可用，请稍后重试。')
      activity.value.push({
        kind: 'error',
        summary: errorMessage,
      })
      if (current) {
        current.status = 'interrupted'
        current.errorMessage = errorMessage
      }
      break
    }
    case 'hitl_required': {
      pendingHitl.value = data
      sessionId.value = String(data.session_id || sessionId.value || '')
      rememberTrace(data)
      activity.value.push({
        kind: 'hitl',
        summary: data.kind === 'tool_permission' ? '等待工具权限确认' : '等待计划确认',
      })
      break
    }
    default:
      break
  }
}

function failCurrentStream(summary: string) {
  const current = streamingMessage()
  if (current) {
    current.status = 'interrupted'
    current.errorMessage = summary
  }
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
        agent_id: opts.agentId,
        strategy: opts.strategy,
        enable_rag: opts.enableRag ?? undefined,
        session_id: sessionId.value || undefined,
        skills: opts.skills || [],
        knowledge_base_ids: opts.knowledgeBaseIds,
      },
      handleEvent,
    )
    // 流正常结束但没收到终态（如连接中断）：保留已生成内容并标记中断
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
  opts: { agentId?: string; strategy?: string; message: string; enableRag?: boolean | null; planSteps?: string[] },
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
        agent_id: opts.agentId,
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
  const payload = pendingHitl.value?.payload as Record<string, unknown> | undefined
  const source = payload?.plan_steps ?? pendingHitl.value?.plan_steps
  return Array.isArray(source) ? (source as string[]) : []
}
