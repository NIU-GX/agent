<template>
  <div class="chat-shell">
    <main class="chat-main">
      <div class="thread-head">
        <div class="thread-heading">
          <span class="thread-title">{{ activeSessionTitle }}</span>
          <button v-if="activeAgentId" type="button" class="agent-context" title="返回 Agent 详情" @click="router.push('/platform')">
            <span class="agent-context-dot" aria-hidden="true" />
            {{ agentContext?.name || activeAgentId }}<template v-if="agentContext?.version"> · {{ agentContext.version }}</template>
          </button>
        </div>
        <span class="thread-actions">
          <span v-if="sessionId" class="session-id" :title="sessionId">{{ shortId }}</span>
          <!-- 会话操作菜单：重命名 / 删除 -->
          <div v-if="sessionId" class="head-menu" @click.stop>
            <button type="button" class="icon-btn" title="会话操作" @click="menuOpen = !menuOpen">
              <span aria-hidden="true">⋯</span>
            </button>
            <div v-if="menuOpen" class="menu-pop">
              <button
                type="button"
                class="menu-item"
                @click="menuOpen = false; renameActive()"
              >
                重命名会话
              </button>
              <button
                type="button"
                class="menu-item danger"
                @click="menuOpen = false; deleteActive()"
              >
                删除会话
              </button>
            </div>
          </div>
        </span>
      </div>

      <div ref="threadRef" class="thread" @scroll="onThreadScroll" @click="onThreadClick">
        <div v-if="!messages.length && !loading" class="welcome">
          <div class="welcome-mark" aria-hidden="true">A</div>
          <p class="welcome-kicker">{{ activeAgentId ? 'ACTIVE AGENT' : 'Agent Platform' }}</p>
          <h1>{{ activeAgentId ? `运行 ${agentContext?.name || activeAgentId}` : '今天想一起解决什么？' }}</h1>
          <p>{{ activeAgentId ? `当前使用 ${agentContext?.version || 'active Release'} 配置` : '从企业知识、公开信息或一段语音开始。' }}</p>
          <div class="suggestions">
            <button v-for="s in suggestions" :key="s" type="button" class="chip" @click="useSuggestion(s)">
              {{ s }}
            </button>
          </div>
        </div>

        <div v-else class="column">
          <template v-for="msg in renderedMessages" :key="msg.id">
            <div v-if="msg.role === 'user'" class="msg user">
              <div class="bubble">{{ msg.content }}</div>
              <div class="avatar user" aria-hidden="true">我</div>
            </div>

            <div v-else class="msg assistant">
              <div class="avatar" aria-hidden="true">A</div>
              <div class="content">
                <!-- 生成中断且无内容：醒目错误条 -->
                <div v-if="msg.status === 'interrupted' && !msg.content" class="interrupted">
                  {{ msg.errorMessage || '生成中断，请重试或换个问法。' }}
                </div>
                <template v-else>
                  <div class="prose md" v-html="msg.html" />
                  <span v-if="msg.status === 'streaming'" class="cursor" aria-hidden="true" />
                  <p v-if="msg.status === 'interrupted'" class="interrupted-note">
                    {{ msg.errorMessage || '生成中断，以上内容可能不完整。' }}
                  </p>
                </template>

                <div v-if="msg.status === 'done'" class="answer-actions">
                  <button type="button" class="answer-action" @click="copyText(msg.content, '已复制回答')">
                    复制
                  </button>
                  <button
                    type="button"
                    class="answer-action"
                    :class="{ voted: feedbackState[msg.id] === 'up' }"
                    :disabled="Boolean(feedbackState[msg.id])"
                    title="有帮助"
                    @click="vote(msg, 'up')"
                  >
                    {{ feedbackState[msg.id] === 'up' ? '已赞' : '赞' }}
                  </button>
                  <button
                    type="button"
                    class="answer-action"
                    :class="{ voted: feedbackState[msg.id] === 'down' }"
                    :disabled="Boolean(feedbackState[msg.id])"
                    title="无帮助，将归集到评测 badcase"
                    @click="openFeedback(msg)"
                  >
                    {{ feedbackState[msg.id] === 'down' ? '已踩' : '踩' }}
                  </button>
                  <button
                    type="button"
                    class="answer-action"
                    :disabled="speaking"
                    title="朗读回答"
                    @click="playAnswer(msg)"
                  >
                    {{ speaking ? '正在合成' : '朗读' }}
                  </button>
                  <label v-if="voiceOptions.length" class="voice-picker">
                    <span>音色</span>
                    <select v-model="selectedVoice" aria-label="播报音色">
                      <option v-for="voice in voiceOptions" :key="voice" :value="voice">{{ voice }}</option>
                    </select>
                  </label>
                </div>
              </div>
            </div>
          </template>

          <!-- 本轮执行过程（v2 事件流：工具按 call_id 配对，可折叠） -->
          <div v-if="activity.length" class="activity">
            <button type="button" class="activity-toggle" @click="showActivity = !showActivity">
              <span>{{ showActivity ? '收起过程' : '查看过程' }}</span>
              <span class="count">{{ activity.length }}</span>
            </button>
            <ul v-show="showActivity" class="activity-list">
              <li v-for="(item, idx) in activity" :key="idx" :class="activityClass(item)">
                <span class="tag">{{ labelOf(item) }}</span>
                <!-- 工具卡：call_id 配对，进行中 / 成功 / 失败 -->
                <span v-if="item.kind === 'tool'" class="detail">
                  <span class="state-dot" :class="item.state" aria-hidden="true">{{
                    item.state === 'running' ? '…' : item.state === 'ok' ? '✓' : '✕'
                  }}</span>
                  <span class="tool-name">{{ item.name }}</span>
                  <code v-if="item.arguments" class="tool-args">{{ item.arguments }}</code>
                  <em v-if="item.errorCode" class="tool-error">{{ item.errorCode }}</em>
                </span>
                <!-- 子代理卡 -->
                <span v-else-if="item.kind === 'agent'" class="detail">
                  <span class="state-dot" :class="item.state" aria-hidden="true">{{
                    item.state === 'running' ? '…' : item.state === 'ok' ? '✓' : '✕'
                  }}</span>
                  <span class="tool-name">{{ item.name }}</span>
                  <span v-if="item.goal" class="tool-goal">{{ item.goal }}</span>
                </span>
                <template v-else>
                  <a
                    v-if="'href' in item && item.href"
                    class="detail link"
                    :href="item.href"
                    target="_blank"
                    rel="noopener noreferrer"
                  >{{ item.summary }}</a>
                  <span v-else class="detail">{{ item.summary }}</span>
                </template>
              </li>
            </ul>
            <p v-if="langfuseUrl" class="trace-link-wrap">
              <a class="trace-link" :href="langfuseUrl" target="_blank" rel="noopener noreferrer">
                在 Langfuse 查看追踪
              </a>
            </p>
          </div>

          <div v-if="pendingHitl" class="hitl">
            <div class="hitl-head">
              {{ pendingHitl.kind === 'tool_permission' ? '需要你确认工具调用' : '需要你确认执行计划' }}
            </div>
            <ol v-if="hitlSteps.length" class="plan">
              <li v-for="(step, i) in hitlSteps" :key="i">{{ step }}</li>
            </ol>
            <pre v-else>{{ JSON.stringify(pendingHitl.payload ?? pendingHitl, null, 2) }}</pre>
            <div class="hitl-actions">
              <button type="button" class="btn primary" :disabled="loading" @click="resumeTurn(true)">
                批准继续
              </button>
              <button type="button" class="btn ghost" :disabled="loading" @click="resumeTurn(false)">
                拒绝
              </button>
            </div>
          </div>
        </div>

        <button
          v-if="!autoFollow"
          type="button"
          class="scroll-bottom"
          title="回到底部"
          @click="jumpBottom"
        >
          ↓ 回到底部
        </button>
      </div>

      <div class="dock">
        <div class="composer">
          <div v-if="recording || transcribing" class="voice-status" :class="{ recording }">
            <span class="voice-pulse" aria-hidden="true" />
            <span>{{ recording ? '正在录音' : '正在将语音转换为文字…' }}</span>
            <button v-if="recording" type="button" class="voice-cancel" @click="cancelVoiceInput">取消</button>
          </div>
          <div v-if="!activeAgentId && mentionedAgent" class="skill-chips">
            <button type="button" class="agent-mention-chip" :title="`取消使用 ${mentionedAgent.name}`" @click="clearMentionedAgent">
              @{{ mentionedAgent.name }}<span aria-hidden="true">×</span>
            </button>
          </div>
          <div v-if="!isAgentRun && selectedSkills.length" class="skill-chips">
            <button
              v-for="name in selectedSkills"
              :key="name"
              type="button"
              class="skill-chip"
              :title="`移除 ${name}`"
              @click="removeSkill(name)"
            >
              /{{ name }}
              <span aria-hidden="true">×</span>
            </button>
          </div>
          <div class="input-wrap">
            <div v-if="!activeAgentId && mentionOpen" class="slash-pop agent-mention-pop" @mousedown.prevent>
              <div class="slash-head">选择 Agent</div>
              <button
                v-for="(agent, idx) in filteredMentionAgents"
                :key="agent.agentId"
                type="button"
                class="slash-item"
                :class="{ on: idx === mentionIndex }"
                @mouseenter="mentionIndex = idx"
                @click="pickMentionAgent(agent)"
              >
                <strong>@{{ agent.name }}</strong>
                <em>{{ agent.version }} · {{ agent.agentId }}</em>
              </button>
              <div v-if="mentionAgentsLoading" class="slash-empty">正在加载可用 Agent…</div>
              <div v-else-if="!filteredMentionAgents.length" class="slash-empty">{{ mentionAgentsError || '没有可用 Agent' }}</div>
            </div>
            <div v-if="!isAgentRun && slashOpen" class="slash-pop" @mousedown.prevent>
              <div class="slash-head">选择 Skill</div>
              <button
                v-for="(s, idx) in filteredSkills"
                :key="s.name"
                type="button"
                class="slash-item"
                :class="{ on: idx === slashIndex }"
                @mouseenter="slashIndex = idx"
                @click="pickSlashSkill(s.name)"
              >
                <strong>/{{ s.name }}</strong>
                <em>{{ s.description || '无描述' }}</em>
              </button>
              <div v-if="!filteredSkills.length" class="slash-empty">
                {{ skillsLoadError || '没有匹配的 Skill' }}
              </div>
              <div v-else-if="skillsLoadError" class="slash-note">{{ skillsLoadError }}</div>
            </div>
            <textarea
              v-model="message"
              rows="1"
              :disabled="loading"
              :placeholder="isAgentRun ? `向 ${runAgentName} 发送消息` : '输入消息，输入 @ 选择 Agent，或用 / 选择 Skill…'"
              @keydown="onKeydown"
              @input="onInput"
              ref="inputRef"
            />
          </div>
          <div class="composer-bar">
            <div class="tools" @click.stop>
              <span v-if="isAgentRun" class="release-managed">{{ activeAgentId ? (agentContextError || '能力与知识库由 active Release 管理') : `${mentionedAgent?.name} 的能力与知识库由 active Release 管理` }}</span>
              <button
                v-if="!isAgentRun"
                type="button"
                class="composer-tool"
                :class="{ on: slashOpen || selectedSkills.length > 0 }"
                title="添加技能"
                @click.stop="openSlashFromButton"
              >
                <span aria-hidden="true">＋</span><span>技能</span>
              </button>
              <button
                v-if="!isAgentRun"
                type="button"
                class="composer-tool settings-trigger"
                :class="{ on: settingsOpen }"
                title="对话偏好"
                @click="toggleSettings"
              >
                <span aria-hidden="true">☰</span><span>{{ preferenceLabel }}</span>
              </button>
              <div v-if="!isAgentRun && settingsOpen" class="settings-pop">
                <div class="settings-section">
                  <span class="settings-label">知识库</span>
                  <div class="settings-options" role="group" aria-label="RAG">
                    <button
                      v-for="opt in ragOptions"
                      :key="String(opt.value)"
                      type="button"
                      :class="{ on: enableRag === opt.value }"
                      @click="enableRag = opt.value"
                    >{{ opt.label }}</button>
                  </div>
                </div>
                <div v-if="enableRag !== false && kbOptions.length" class="settings-section">
                  <span class="settings-label">检索范围（可多选，默认全部）</span>
                  <div class="kb-options">
                    <label v-for="kb in kbOptions" :key="kb.id" class="kb-option">
                      <input type="checkbox" :value="kb.id" v-model="selectedKbIds" />
                      <span>{{ kb.name }}</span>
                    </label>
                  </div>
                </div>
              </div>
            </div>
            <button
              type="button"
              class="send primary-action"
              :class="{ 'is-voice': !message.trim() && !recording && !transcribing, 'is-cancel': transcribing, 'is-recording': recording, 'is-loading': loading }"
              :disabled="loading"
              :aria-label="primaryActionTitle"
              :title="primaryActionTitle"
              @click="handlePrimaryAction"
            >
              <!-- 加载中 -->
              <span v-if="loading" class="spin" aria-hidden="true" />
              <!-- 取消转写 -->
              <svg v-else-if="transcribing" class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
              <!-- 录音中：停止 -->
              <svg v-else-if="recording" class="ic" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                <rect x="7" y="7" width="10" height="10" rx="2" />
              </svg>
              <!-- 有文字：发送 -->
              <svg v-else-if="message.trim()" class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M12 19V5M5 12l7-7 7 7" />
              </svg>
              <!-- 空输入：麦克风 -->
              <svg v-else class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <rect x="9" y="3" width="6" height="11" rx="3" />
                <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
              </svg>
            </button>
          </div>
        </div>
        <p class="hint">
          <span>Enter 发送 · Shift+Enter 换行 · 空输入可语音提问</span>
        </p>
      </div>
    </main>

    <!-- 负反馈补充说明 -->
    <div v-if="feedbackTarget" class="feedback-modal" @click.self="feedbackTarget = null">
      <div class="feedback-card">
        <h3>反馈「没有帮助」</h3>
        <p class="feedback-sub">该案例会带上会话与追踪标识归集到评测 badcase。</p>
        <textarea
          v-model="feedbackReason"
          rows="3"
          placeholder="可补充原因（选填），例如：答非所问 / 引用过时 / 有事实错误…"
        />
        <div class="feedback-actions">
          <button type="button" class="btn ghost" @click="feedbackTarget = null">取消</button>
          <button type="button" class="btn primary" @click="submitFeedback">提交</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { fetchSkills, type SkillCatalogItem } from '../api/capabilities'
import { sendChatFeedback } from '../api/chat'
import { listKnowledgeBases, type KnowledgeBaseItem } from '../api/documents'
import { fetchPlatformAgents, fetchPlatformReleases } from '../api/platform'
import { getVoiceOptions, synthesizeSpeech, transcribeAudio } from '../api/voice'
import {
  activity,
  labelOf,
  loadSession,
  loading,
  messages,
  pendingHitl,
  planSteps,
  resetConversation,
  resume,
  send,
  sessionId,
  langfuseUrl,
  type ActivityItem,
} from '../composables/useConversation'
import {
  invalidateSessions,
  lastActiveSessionId,
  refreshSessions,
  rememberActiveSession,
  removeSession,
  renameSession,
  sessions,
} from '../composables/useSessions'
import { codeTextOf, renderMarkdown } from '../utils/markdown'

const route = useRoute()
const router = useRouter()
const activeAgentId = computed(() => typeof route.query.agent === 'string' ? route.query.agent : '')
const agentContext = ref<{ name: string; version: string } | null>(null)
const agentContextError = ref('')
type MentionAgent = { agentId: string; name: string; version: string }
const mentionedAgent = ref<MentionAgent | null>(null)
const mentionAgents = ref<MentionAgent[]>([])
const mentionAgentsLoading = ref(false)
const mentionAgentsLoaded = ref(false)
const mentionAgentsError = ref('')
const isAgentRun = computed(() => Boolean(activeAgentId.value || mentionedAgent.value))
const runAgentId = computed(() => activeAgentId.value || mentionedAgent.value?.agentId || '')
const runAgentName = computed(() => activeAgentId.value
  ? agentContext.value?.name || activeAgentId.value
  : mentionedAgent.value?.name || 'Agent')

/* ---------------- 偏好 ---------------- */
// 策略由后端自动路由；前端不暴露已经收敛为 policy 的内部实现名。
const strategy = 'auto'
const enableRag = ref<boolean | null>(null)
const selectedKbIds = ref<string[]>([])
const kbOptions = ref<KnowledgeBaseItem[]>([])

const ragOptions = [
  { value: null as boolean | null, label: 'RAG·Auto', title: '由意图路由决定是否检索知识库' },
  { value: true as boolean | null, label: '开', title: '强制启用知识库检索' },
  { value: false as boolean | null, label: '关', title: '强制关闭知识库检索' },
]

const suggestions = [
  '对比两份政策文档的差异并给出结论',
  '检索知识库中关于权限审批的流程',
  '用计算器核对这段费用合计是否正确',
  '搜索一下最新的公开行业资讯并总结',
]

/* ---------------- 本地 UI 状态 ---------------- */
const message = ref('')
const showActivity = ref(false)
const settingsOpen = ref(false)
const slashOpen = ref(false)
const slashIndex = ref(0)
const mentionOpen = ref(false)
const mentionIndex = ref(0)
const menuOpen = ref(false)
const threadRef = ref<HTMLElement | null>(null)
const inputRef = ref<HTMLTextAreaElement | null>(null)
const autoFollow = ref(true)
const feedbackState = reactive<Record<string, 'up' | 'down'>>({})
type FeedbackTarget = { id: string; content: string; runId?: string | null; traceId?: string | null }
const feedbackTarget = ref<FeedbackTarget | null>(null)
const feedbackReason = ref('')

/* ---------------- Skills ---------------- */
const skillOptions = ref<SkillCatalogItem[]>([])
const skillsLoadError = ref('')
const selectedSkills = ref<string[]>([])

const FALLBACK_SKILLS: SkillCatalogItem[] = [
  {
    name: 'kb-qa',
    description: '企业知识库问答：优先检索、强制引用，可解锁 http_get',
    tools: ['http_get'],
  },
  {
    name: 'calc-assist',
    description: '数值与算术辅助：优先用 calculator，避免心算错误',
    tools: ['calculator'],
  },
  {
    name: 'web-research',
    description: '公网调研：web_search + http_get，注明来源',
    tools: ['web_search', 'http_get'],
  },
]

/* ---------------- 语音 ---------------- */
const voiceOptions = ref<string[]>([])
const selectedVoice = ref(localStorage.getItem('voice') || '')
const recording = ref(false)
const transcribing = ref(false)
const speaking = ref(false)
let recorder: MediaRecorder | null = null
let recordedChunks: Blob[] = []
let playbackUrl: string | null = null
let transcriptionAbortController: AbortController | null = null
let discardRecording = false

/* ---------------- 派生 ---------------- */
const renderedMessages = computed(() =>
  messages.value.map((msg) => ({
    ...msg,
    html: renderMarkdown(msg.content, { highlight: msg.status === 'done' }),
  })),
)

/** 过程条目 CSS 类：工具/子代理卡与其余信息条目统一着色 */
function activityClass(item: ActivityItem): string {
  return item.kind
}

const shortId = computed(() => (sessionId.value || '').slice(0, 8))
const hitlSteps = computed(() => planSteps())
const activeSessionTitle = computed(() => {
  if (!sessionId.value) return '新对话'
  const found = sessions.value.find((item) => item.id === sessionId.value)
  return found?.title || '对话'
})

const preferenceLabel = computed(() => {
  const rag = enableRag.value === true ? '知识库开' : enableRag.value === false ? '知识库关' : '自动'
  const kb = selectedKbIds.value.length ? `·${selectedKbIds.value.length}库` : ''
  return `${rag}${kb}`
})

const primaryActionTitle = computed(() => {
  if (transcribing.value) return '取消语音转写'
  if (recording.value) return '结束录音并转写'
  return message.value.trim() ? '发送文字消息' : '开始语音输入'
})

const slashMatch = computed(() => {
  const m = message.value.match(/(^|[\s\n])\/([^\s\n]*)$/)
  if (!m) return null
  return { prefix: m[1], query: (m[2] || '').toLowerCase() }
})

const mentionMatch = computed(() => {
  const m = message.value.match(/(^|[\s\n])@([^\s@]*)$/)
  if (!m) return null
  return { prefix: m[1], query: (m[2] || '').toLowerCase() }
})

const filteredSkills = computed(() => {
  const q = slashMatch.value?.query ?? ''
  const list = skillOptions.value.length ? skillOptions.value : FALLBACK_SKILLS
  if (!q) return list
  return list.filter(
    (s) => s.name.toLowerCase().includes(q) || (s.description || '').toLowerCase().includes(q),
  )
})

const filteredMentionAgents = computed(() => {
  const query = mentionMatch.value?.query || ''
  if (!query) return mentionAgents.value
  return mentionAgents.value.filter((agent) => (
    agent.name.toLowerCase().includes(query) || agent.agentId.toLowerCase().includes(query)
  ))
})

/* ---------------- 会话历史 ---------------- */
async function selectSession(id: string) {
  if (sessionId.value === id && messages.value.length) {
    return
  }
  showActivity.value = false
  settingsOpen.value = false
  await loadSession(id)
  rememberActiveSession(id)
  autoFollow.value = true
  void nextTick(() => jumpBottom())
  if (route.query.session !== id) {
    void router.replace({ query: { session: id } })
  }
}

async function renameActive() {
  if (!sessionId.value) return
  const current = sessions.value.find((item) => item.id === sessionId.value)
  try {
    const { value } = await ElMessageBox.prompt('会话标题', '重命名会话', {
      inputValue: current?.title || '',
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputPattern: /\S+/,
      inputErrorMessage: '标题不能为空',
    })
    await renameSession(sessionId.value, value.trim())
    ElMessage.success('已重命名')
  } catch {
    // 用户取消
  }
}

async function deleteActive() {
  if (!sessionId.value) return
  const current = sessions.value.find((item) => item.id === sessionId.value)
  try {
    await ElMessageBox.confirm(`删除会话「${current?.title || '未命名'}」？其消息将一并删除。`, '删除会话', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning',
    })
  } catch {
    return
  }
  try {
    await removeSession(sessionId.value)
    ElMessage.success('已删除')
    resetConversation()
    void router.replace({ query: {} })
  } catch (error) {
    ElMessage.error(`删除失败：${String(error)}`)
  }
}

function startNewChat() {
  resetConversation()
  rememberActiveSession(null)
  showActivity.value = false
  settingsOpen.value = false
  if (route.query.session) void router.replace({ query: {} })
  void nextTick(() => {
    autoResize()
    inputRef.value?.focus()
  })
}

watch(sessionId, (id) => rememberActiveSession(id))

/* ---------------- 滚动纪律 ---------------- */
function nearBottom(el: HTMLElement) {
  return el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

function onThreadScroll() {
  const el = threadRef.value
  if (!el) return
  autoFollow.value = nearBottom(el)
}

function jumpBottom() {
  const el = threadRef.value
  if (!el) return
  autoFollow.value = true
  el.scrollTop = el.scrollHeight
}

watch(renderedMessages, () => {
  if (autoFollow.value) void nextTick(() => jumpBottom())
})
watch([activity, pendingHitl], () => {
  if (autoFollow.value) void nextTick(() => jumpBottom())
})

/* 过程可见性：中断确认 / 错误到达时自动展开 */
watch(
  activity,
  (list) => {
    const last = list[list.length - 1]
    if (last && ['hitl', 'error'].includes(last.kind)) showActivity.value = true
  },
  { deep: true },
)

/* ---------------- 发送 / 恢复 ---------------- */
async function sendCurrent() {
  const payload = message.value
    .replace(/(^|\s)\/[^\s]*$/, (_, sp) => (sp === ' ' ? ' ' : ''))
    .trim()
  if (!payload || loading.value) return
  message.value = ''
  showActivity.value = false
  slashOpen.value = false
  mentionOpen.value = false
  settingsOpen.value = false
  void nextTick(autoResize)
  autoFollow.value = true
  await send(payload, {
    agentId: runAgentId.value || undefined,
    strategy,
    enableRag: enableRag.value,
    skills: selectedSkills.value,
    knowledgeBaseIds: selectedKbIds.value.length ? selectedKbIds.value : undefined,
  })
  invalidateSessions()
}

async function resumeTurn(approved: boolean) {
  const lastUser = [...messages.value].reverse().find((item) => item.role === 'user')
  await resume(approved, {
    agentId: runAgentId.value || undefined,
    strategy: 'plan_execute',
    message: lastUser?.content || '',
    enableRag: enableRag.value,
    planSteps: hitlSteps.value,
  })
  invalidateSessions()
}

/* ---------------- 消息操作 ---------------- */
async function copyText(text: string, tip: string) {
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success(tip)
  } catch {
    ElMessage.error('复制失败：浏览器未授权剪贴板')
  }
}

/** 事件委托：代码块复制按钮（由 markdown 管线注入）。 */
function onThreadClick(event: MouseEvent) {
  const target = event.target as HTMLElement | null
  const button = target?.closest?.('.code-copy') as HTMLElement | null
  if (!button) return
  const text = codeTextOf(button.closest('.code-block-wrap') as HTMLElement | null)
  if (text !== null) void copyText(text, '已复制代码')
}

function questionBefore(msgId: string) {
  const idx = messages.value.findIndex((item) => item.id === msgId)
  for (let i = idx - 1; i >= 0; i -= 1) {
    if (messages.value[i].role === 'user') return messages.value[i].content
  }
  return ''
}

async function vote(msg: FeedbackTarget, verdict: 'up' | 'down') {
  if (verdict === 'down') {
    feedbackTarget.value = msg
    feedbackReason.value = ''
    return
  }
  try {
    await sendChatFeedback({
      question: questionBefore(msg.id),
      verdict: 'up',
      session_id: sessionId.value,
      run_id: msg.runId || null,
      trace_id: msg.traceId || null,
    })
    feedbackState[msg.id] = 'up'
    ElMessage.success('感谢反馈')
  } catch (error) {
    ElMessage.error(`反馈失败：${String(error)}`)
  }
}

function openFeedback(msg: FeedbackTarget) {
  feedbackTarget.value = msg
  feedbackReason.value = ''
}

async function submitFeedback() {
  const msg = feedbackTarget.value
  if (!msg) return
  try {
    await sendChatFeedback({
      question: questionBefore(msg.id),
      verdict: 'down',
      reason: feedbackReason.value.trim() || undefined,
      session_id: sessionId.value,
      run_id: msg.runId || null,
      trace_id: msg.traceId || null,
    })
    feedbackState[msg.id] = 'down'
    feedbackTarget.value = null
    ElMessage.success('已记录，将用于评测改进')
  } catch (error) {
    ElMessage.error(`反馈失败：${String(error)}`)
  }
}

async function playAnswer(msg: { content: string }) {
  if (!msg.content || speaking.value) return
  speaking.value = true
  try {
    const blob = await synthesizeSpeech(msg.content, selectedVoice.value || undefined)
    if (playbackUrl) URL.revokeObjectURL(playbackUrl)
    playbackUrl = URL.createObjectURL(blob)
    const audio = new Audio(playbackUrl)
    await new Promise<void>((resolve, reject) => {
      audio.onended = () => resolve()
      audio.onerror = () => reject(new Error('音频播放失败'))
      void audio.play().catch(reject)
    })
  } catch (error) {
    activity.value.push({ kind: 'error', summary: String(error) })
    showActivity.value = true
  } finally {
    speaking.value = false
  }
}

/* ---------------- Slash 菜单 ---------------- */
function useSuggestion(text: string) {
  message.value = text
  void nextTick(() => {
    autoResize()
    inputRef.value?.focus()
  })
}

function syncSlashMenu() {
  if (isAgentRun.value || mentionMatch.value) {
    slashOpen.value = false
    slashIndex.value = 0
    return
  }
  if (slashMatch.value) {
    slashOpen.value = true
    const max = Math.max(filteredSkills.value.length - 1, 0)
    slashIndex.value = Math.min(slashIndex.value, max)
  } else {
    slashOpen.value = false
    slashIndex.value = 0
  }
}

async function loadMentionAgents() {
  if (mentionAgentsLoading.value || mentionAgentsLoaded.value) return
  mentionAgentsLoading.value = true
  mentionAgentsError.value = ''
  try {
    const [agentResult, releaseResult] = await Promise.all([
      fetchPlatformAgents(),
      fetchPlatformReleases(),
    ])
    mentionAgents.value = agentResult.items.flatMap((agent) => {
      const release = releaseResult.items.find((item) => item.id === agent.current_release_id)
        || releaseResult.items.find((item) => item.agent_id === agent.agent_id && item.status === 'active')
      return release ? [{ agentId: agent.agent_id, name: agent.name, version: release.version }] : []
    })
  } catch (cause) {
    mentionAgents.value = []
    mentionAgentsError.value = cause instanceof Error ? cause.message : '可用 Agent 加载失败'
  } finally {
    mentionAgentsLoaded.value = true
    mentionAgentsLoading.value = false
  }
}

function syncMentionMenu() {
  if (activeAgentId.value || mentionedAgent.value || !mentionMatch.value) {
    mentionOpen.value = false
    mentionIndex.value = 0
    return
  }
  mentionOpen.value = true
  slashOpen.value = false
  const max = Math.max(filteredMentionAgents.value.length - 1, 0)
  mentionIndex.value = Math.min(mentionIndex.value, max)
  void loadMentionAgents()
}

function onInput() {
  autoResize()
  syncMentionMenu()
  syncSlashMenu()
}

watch(message, () => {
  syncMentionMenu()
  syncSlashMenu()
})

function openSlashFromButton() {
  if (isAgentRun.value) return
  const el = inputRef.value
  if (slashMatch.value) {
    slashOpen.value = true
    el?.focus()
    return
  }
  const base = message.value
  message.value = base && !/[\s\n]$/.test(base) ? `${base} /` : `${base}/`
  void nextTick(() => {
    autoResize()
    syncSlashMenu()
    el?.focus()
    if (el) {
      const len = message.value.length
      el.setSelectionRange(len, len)
    }
  })
}

function stripSlashToken() {
  message.value = message.value
    .replace(/(^|\s)\/[^\s]*$/, (_, sp) => (sp === ' ' ? ' ' : ''))
    .replace(/\s+$/, '')
}

function stripMentionToken() {
  message.value = message.value
    .replace(/(^|\s)@[^\s@]*$/, (_, sp) => (sp === ' ' ? ' ' : ''))
    .replace(/\s+$/, '')
}

function pickMentionAgent(agent: MentionAgent) {
  mentionedAgent.value = agent
  selectedSkills.value = []
  selectedKbIds.value = []
  enableRag.value = null
  stripMentionToken()
  mentionOpen.value = false
  mentionIndex.value = 0
  void nextTick(() => {
    autoResize()
    inputRef.value?.focus()
  })
}

function clearMentionedAgent() {
  mentionedAgent.value = null
  void nextTick(() => inputRef.value?.focus())
}

function pickSlashSkill(name: string) {
  if (!selectedSkills.value.includes(name)) {
    selectedSkills.value = [...selectedSkills.value, name]
  }
  stripSlashToken()
  slashOpen.value = false
  slashIndex.value = 0
  void nextTick(() => {
    autoResize()
    inputRef.value?.focus()
  })
}

function removeSkill(name: string) {
  selectedSkills.value = selectedSkills.value.filter((n) => n !== name)
}

function onKeydown(e: KeyboardEvent) {
  if (mentionOpen.value && filteredMentionAgents.value.length) {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      mentionIndex.value = (mentionIndex.value + 1) % filteredMentionAgents.value.length
      return
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault()
      mentionIndex.value = (mentionIndex.value - 1 + filteredMentionAgents.value.length) % filteredMentionAgents.value.length
      return
    }
    if ((e.key === 'Enter' && !e.shiftKey) || e.key === 'Tab') {
      e.preventDefault()
      const agent = filteredMentionAgents.value[mentionIndex.value]
      if (agent) pickMentionAgent(agent)
      return
    }
  }
  if (mentionOpen.value && e.key === 'Escape') {
    e.preventDefault()
    stripMentionToken()
    mentionOpen.value = false
    return
  }
  if (slashOpen.value && filteredSkills.value.length) {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      slashIndex.value = (slashIndex.value + 1) % filteredSkills.value.length
      return
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault()
      slashIndex.value =
        (slashIndex.value - 1 + filteredSkills.value.length) % filteredSkills.value.length
      return
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      const skill = filteredSkills.value[slashIndex.value]
      if (skill) pickSlashSkill(skill.name)
      return
    }
    if (e.key === 'Tab') {
      e.preventDefault()
      const skill = filteredSkills.value[slashIndex.value]
      if (skill) pickSlashSkill(skill.name)
      return
    }
    if (e.key === 'Escape') {
      e.preventDefault()
      stripSlashToken()
      slashOpen.value = false
      return
    }
  }
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    void sendCurrent()
  }
}

function toggleSettings() {
  settingsOpen.value = !settingsOpen.value
  if (settingsOpen.value && !kbOptions.value.length) {
    void listKnowledgeBases()
      .then((res) => {
        kbOptions.value = res.items || []
      })
      .catch(() => {
        kbOptions.value = []
      })
  }
}

function onDocClick(e: MouseEvent) {
  const target = e.target as HTMLElement | null
  if (!target?.closest('.composer') && !target?.closest('.head-menu')) {
    slashOpen.value = false
    mentionOpen.value = false
    settingsOpen.value = false
    menuOpen.value = false
  }
}

/* ---------------- 语音 ---------------- */
async function startRecording() {
  if (recording.value || transcribing.value || loading.value) return
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    recordedChunks = []
    discardRecording = false
    const activeRecorder = new MediaRecorder(stream)
    recorder = activeRecorder
    activeRecorder.ondataavailable = (event) => {
      if (event.data.size) recordedChunks.push(event.data)
    }
    activeRecorder.onstop = async () => {
      recording.value = false
      stream.getTracks().forEach((track) => track.stop())
      if (discardRecording || !recordedChunks.length) {
        discardRecording = false
        recordedChunks = []
        recorder = null
        return
      }
      const type = activeRecorder.mimeType || 'audio/webm'
      const blob = new Blob(recordedChunks, { type })
      transcribing.value = true
      const controller = new AbortController()
      transcriptionAbortController = controller
      try {
        const result = await transcribeAudio(blob, 'recording.webm', sessionId.value, controller.signal)
        message.value = result.text
        await nextTick()
        autoResize()
        inputRef.value?.focus()
      } catch (error) {
        if (!controller.signal.aborted) {
          activity.value.push({ kind: 'error', summary: String(error) })
          showActivity.value = true
        }
      } finally {
        if (transcriptionAbortController === controller) {
          transcriptionAbortController = null
          transcribing.value = false
        }
        recordedChunks = []
        if (recorder === activeRecorder) recorder = null
      }
    }
    activeRecorder.start()
    recording.value = true
  } catch (error) {
    activity.value.push({ kind: 'error', summary: `无法录音: ${String(error)}` })
    showActivity.value = true
  }
}

function finishRecording() {
  if (recording.value && recorder?.state === 'recording') recorder.stop()
}

function cancelVoiceInput() {
  if (recording.value && recorder?.state === 'recording') {
    discardRecording = true
    recorder.stop()
    return
  }
  transcriptionAbortController?.abort()
}

function handlePrimaryAction() {
  if (loading.value) return
  if (transcribing.value) {
    cancelVoiceInput()
  } else if (recording.value) {
    finishRecording()
  } else if (message.value.trim()) {
    void sendCurrent()
  } else {
    void startRecording()
  }
}

watch(selectedVoice, (value) => {
  if (value) localStorage.setItem('voice', value)
})

function autoResize() {
  const el = inputRef.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, 160)}px`
}

async function loadAgentContext(agentId: string) {
  agentContext.value = null
  agentContextError.value = ''
  if (!agentId) return
  try {
    const [agentResult, releaseResult] = await Promise.all([
      fetchPlatformAgents(),
      fetchPlatformReleases(agentId),
    ])
    const agent = agentResult.items.find((item) => item.agent_id === agentId)
    const release = releaseResult.items.find((item) => item.id === agent?.current_release_id)
      || releaseResult.items.find((item) => item.status === 'active')
    agentContext.value = {
      name: agent?.name || agentId,
      version: release?.version || '',
    }
    if (!release) agentContextError.value = '没有可用的 active Release'
  } catch (cause) {
    agentContext.value = { name: agentId, version: '' }
    agentContextError.value = cause instanceof Error ? cause.message : 'Agent 信息加载失败'
  }
}

/* ---------------- 生命周期 ---------------- */
onMounted(async () => {
  document.addEventListener('click', onDocClick)

  void refreshSessions(true)
  void loadAgentContext(activeAgentId.value)

  const querySession = route.query.session
  const restoreId = typeof querySession === 'string' && querySession ? querySession : lastActiveSessionId()
  if (restoreId) {
    await loadSession(restoreId)
    if (!messages.value.length) rememberActiveSession(null)
    autoFollow.value = true
    void nextTick(() => jumpBottom())
  }

  try {
    const res = await fetchSkills()
    skillOptions.value = res.items || []
    skillsLoadError.value = ''
    if (!skillOptions.value.length) {
      skillOptions.value = FALLBACK_SKILLS
      skillsLoadError.value = '未从服务端读到 Skills，已使用本地列表'
    }
  } catch {
    skillOptions.value = FALLBACK_SKILLS
    skillsLoadError.value = '后端未连接，已使用本地 Skill 列表'
  }
  try {
    const options = await getVoiceOptions()
    voiceOptions.value = options.voices
    if (!voiceOptions.value.includes(selectedVoice.value)) selectedVoice.value = options.default_voice
  } catch {
    voiceOptions.value = []
  }
  inputRef.value?.focus()
})

watch(
  () => route.query.session,
  (value) => {
    const id = typeof value === 'string' ? value : ''
    if (id && id !== sessionId.value) void selectSession(id)
  },
)

watch(activeAgentId, (agentId) => {
  mentionedAgent.value = null
  selectedSkills.value = []
  selectedKbIds.value = []
  enableRag.value = null
  slashOpen.value = false
  mentionOpen.value = false
  settingsOpen.value = false
  void loadAgentContext(agentId)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocClick)
  if (recorder?.state === 'recording') {
    discardRecording = true
    recorder.stop()
  }
  transcriptionAbortController?.abort()
  if (playbackUrl) URL.revokeObjectURL(playbackUrl)
})
</script>

<style scoped>
.chat-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  width: 100%;
  background: var(--bg);
}

.chat-main {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  width: 100%;
}

/* ---------------- 顶栏 ---------------- */
.thread-head {
  height: 56px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 0 24px;
  border-bottom: 1px solid var(--border);
}

.thread-title {
  font-weight: 600;
  font-size: 15px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  min-width: 0;
}

.thread-heading {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.agent-context {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 280px;
  padding: 4px 7px;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 5px;
  color: var(--ink-2);
  background: var(--bg-soft);
  cursor: pointer;
  font: 500 11px/1.2 var(--font);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.agent-context:hover { border-color: var(--accent); color: var(--accent); }
.agent-context-dot { width: 6px; height: 6px; flex: 0 0 6px; border-radius: 50%; background: var(--ok); }

.thread-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.session-id {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--muted-2);
}

.icon-btn {
  width: 30px;
  height: 30px;
  border: none;
  background: none;
  border-radius: var(--radius-sm);
  color: var(--muted);
  cursor: pointer;
  font-size: 15px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: all 0.12s;
}

.icon-btn:hover {
  background: var(--bg-soft);
  color: var(--ink);
}

.head-menu {
  position: relative;
}

.menu-pop {
  position: absolute;
  right: 0;
  top: calc(100% + 6px);
  min-width: 140px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  box-shadow: var(--shadow);
  padding: 4px;
  z-index: 30;
}

.menu-item {
  display: block;
  width: 100%;
  padding: 8px 12px;
  border: none;
  background: none;
  border-radius: 5px;
  font-size: 13px;
  text-align: left;
  color: var(--ink-2);
  cursor: pointer;
}

.menu-item:hover {
  background: var(--bg-soft);
}

.menu-item.danger {
  color: var(--danger);
}

.menu-item.danger:hover {
  background: var(--danger-soft);
}

/* ---------------- 消息流 ---------------- */
.thread {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  position: relative;
  scrollbar-gutter: stable;
}

.welcome {
  min-height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 40px 24px;
  text-align: center;
}

.welcome-mark {
  width: 44px;
  height: 44px;
  border-radius: 12px;
  background: var(--accent);
  color: #fff;
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 22px;
  margin-bottom: 8px;
}

.welcome-kicker {
  font-size: 12px;
  color: var(--muted-2);
  text-transform: uppercase;
  letter-spacing: 0.08em;
}

.welcome h1 {
  font-size: 1.5rem;
  font-weight: 600;
  margin: 0;
}

.welcome p {
  color: var(--muted);
  margin: 0 0 18px;
}

.suggestions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: center;
  max-width: 640px;
}

.chip {
  padding: 8px 14px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg);
  color: var(--ink-2);
  font-size: 13px;
  cursor: pointer;
  transition: all 0.15s;
}

.chip:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.column {
  max-width: 760px;
  margin: 0 auto;
  padding: 24px 32px 16px;
}

/* 用户消息：右侧对齐 + 轻气泡 + 头像 */
.msg.user {
  display: flex;
  justify-content: flex-end;
  align-items: flex-start;
  gap: 14px;
  padding: 0 0 24px;
}

.msg.user .bubble {
  background: var(--bg-soft);
  border-radius: 12px 2px 12px 12px;
  padding: 10px 14px;
  max-width: 85%;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 14.5px;
}

.msg.user .avatar.user {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent);
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 600;
  flex-shrink: 0;
}

/* 助手消息：左侧无气泡全宽（利于长文阅读） */
.msg.assistant {
  display: flex;
  gap: 14px;
  padding: 0 0 28px;
}

.avatar {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  background: var(--accent);
  color: #fff;
  display: grid;
  place-items: center;
  font-size: 13px;
  font-weight: 700;
  flex-shrink: 0;
}

.content {
  min-width: 0;
  flex: 1;
  font-size: 14.5px;
  line-height: 1.7;
}

.cursor {
  display: inline-block;
  width: 7px;
  height: 16px;
  margin-left: 2px;
  vertical-align: -2px;
  background: var(--accent);
  animation: blink 1s step-start infinite;
}

@keyframes blink {
  50% { opacity: 0; }
}

.interrupted {
  padding: 10px 14px;
  border: 1px solid var(--danger);
  border-radius: var(--radius-sm);
  background: var(--danger-soft);
  color: var(--danger);
  font-size: 13.5px;
}

.interrupted-note {
  margin-top: 8px;
  color: var(--danger);
  font-size: 12.5px;
}

.answer-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 10px;
  opacity: 0;
  transition: opacity 0.15s;
}

.msg.assistant:hover .answer-actions,
.answer-actions:focus-within {
  opacity: 1;
}

.answer-action {
  border: none;
  background: none;
  padding: 5px 9px;
  border-radius: 6px;
  font-size: 12px;
  color: var(--muted);
  cursor: pointer;
  transition: all 0.12s;
}

.answer-action:hover {
  background: var(--bg-soft);
  color: var(--ink);
}

.answer-action.voted {
  color: var(--accent);
  font-weight: 500;
}

.answer-action:disabled {
  cursor: default;
  opacity: 0.8;
}

.voice-picker {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--muted);
}

.voice-picker select {
  border: 1px solid var(--border);
  border-radius: 5px;
  background: var(--bg);
  color: var(--ink-2);
  font-size: 12px;
  padding: 2px 6px;
}

/* ---------------- 执行过程 ---------------- */
.activity {
  margin: 0 0 20px;
  padding: 12px 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg-alt);
  font-size: 13px;
}

.activity-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: none;
  background: none;
  color: var(--muted);
  font-size: 13px;
  cursor: pointer;
  padding: 0;
}

.activity-toggle:hover {
  color: var(--ink);
}

.count {
  background: var(--bg-soft);
  border-radius: 999px;
  padding: 1px 8px;
  font-size: 11.5px;
  color: var(--muted);
}

.activity-list {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.activity-list li {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.activity-list .tag {
  flex-shrink: 0;
}

.activity-list li.intent .tag,
.activity-list li.route .tag { background: var(--accent-soft); color: var(--accent); }
.activity-list li.tool .tag,
.activity-list li.agent .tag { background: var(--warn-soft); color: var(--warn); }
.activity-list li.skill .tag,
.activity-list li.compaction .tag { background: var(--ok-soft); color: var(--ok); }
.activity-list li.error .tag { background: var(--danger-soft); color: var(--danger); }

.detail {
  color: var(--ink-2);
  min-width: 0;
  word-break: break-all;
}

/* 工具 / 子代理卡状态点 */
.state-dot {
  display: inline-block;
  width: 16px;
  text-align: center;
  font-weight: 600;
}
.state-dot.running { color: var(--muted); animation: blink 1s step-start infinite; }
.state-dot.ok { color: var(--ok); }
.state-dot.failed { color: var(--danger); }

.tool-name { font-weight: 500; }

.tool-args {
  margin-left: 6px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--bg-soft);
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: var(--muted);
}

.tool-error {
  margin-left: 6px;
  font-style: normal;
  font-size: 11.5px;
  color: var(--danger);
}

.tool-goal {
  margin-left: 6px;
  font-size: 12px;
  color: var(--muted);
}

.detail.link {
  color: var(--accent);
}

.detail.link:hover {
  text-decoration: underline;
}

.trace-link-wrap {
  margin: 10px 0 0;
}

.trace-link {
  color: var(--accent);
  font-size: 12.5px;
}

.trace-link:hover {
  text-decoration: underline;
}

/* ---------------- HITL ---------------- */
.hitl {
  margin: 0 0 24px;
  padding: 16px 18px;
  border: 1px solid var(--accent);
  border-radius: var(--radius);
  background: var(--accent-soft);
}

.hitl-head {
  font-weight: 600;
  color: var(--accent);
  margin-bottom: 10px;
}

.plan {
  margin: 0 0 12px;
  padding-left: 20px;
  color: var(--ink-2);
  font-size: 13.5px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.hitl pre {
  margin: 0 0 12px;
  padding: 10px 12px;
  background: var(--bg);
  border-radius: var(--radius-sm);
  font-family: var(--font-mono);
  font-size: 12px;
  overflow: auto;
  white-space: pre-wrap;
}

.hitl-actions {
  display: flex;
  gap: 8px;
}

.btn {
  padding: 7px 14px;
  border-radius: var(--radius-sm);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  border: 1px solid transparent;
  transition: all 0.15s;
}

.btn.primary {
  background: var(--accent);
  color: #fff;
}

.btn.primary:hover {
  background: var(--accent-2);
}

.btn.primary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn.ghost {
  color: var(--ink-2);
}

.btn.ghost:hover {
  background: var(--bg-soft);
}

/* ---------------- 回到底部 ---------------- */
.scroll-bottom {
  position: sticky;
  bottom: 16px;
  left: 50%;
  transform: translateX(-50%);
  margin: 0 auto;
  display: block;
  padding: 7px 14px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg);
  color: var(--ink-2);
  font-size: 12.5px;
  cursor: pointer;
  box-shadow: var(--shadow);
  transition: all 0.15s;
}

.scroll-bottom:hover {
  border-color: var(--accent);
  color: var(--accent);
}

/* ---------------- 输入区 ---------------- */
.dock {
  flex-shrink: 0;
  padding: 0 24px 12px;
}

.composer {
  max-width: 760px;
  margin: 0 auto;
}

.voice-status {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 14px;
  margin-bottom: 8px;
  border: 1px solid var(--accent);
  border-radius: var(--radius);
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 13px;
}

.voice-pulse {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent);
  animation: pulse 1.2s ease-in-out infinite;
}

@keyframes pulse {
  50% { transform: scale(1.6); opacity: 0.5; }
}

.voice-cancel {
  margin-left: auto;
  border: none;
  background: none;
  color: var(--accent);
  font-size: 12.5px;
  cursor: pointer;
  text-decoration: underline;
}

.skill-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.skill-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border: 1px solid var(--accent);
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 12px;
  cursor: pointer;
}

.agent-mention-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border: 1px solid color-mix(in srgb, var(--ok) 55%, var(--border));
  border-radius: 999px;
  color: var(--ok);
  background: var(--ok-soft);
  cursor: pointer;
  font: 500 12px var(--font);
}

.agent-mention-chip:hover { color: var(--ink); }

.input-wrap {
  position: relative;
}

textarea {
  width: 100%;
  resize: none;
  overflow-y: hidden;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg);
  color: var(--ink);
  font-size: 14.5px;
  line-height: 1.55;
  padding: 12px 14px 8px;
  font-family: inherit;
  outline: none;
  transition: border-color 0.15s, box-shadow 0.15s;
  max-height: 160px;
}

textarea:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}

textarea::placeholder {
  color: var(--muted-2);
}

textarea:disabled {
  opacity: 0.6;
}

/* Slash 技能菜单 */
.slash-pop {
  position: absolute;
  left: 0;
  right: 0;
  bottom: calc(100% + 8px);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 6px;
  z-index: 20;
  max-height: 280px;
  overflow-y: auto;
}

.slash-head {
  padding: 6px 10px;
  font-size: 11.5px;
  color: var(--muted-2);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.slash-item {
  display: flex;
  flex-direction: column;
  gap: 1px;
  width: 100%;
  text-align: left;
  border: none;
  background: none;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  cursor: pointer;
}

.slash-item.on,
.slash-item:hover {
  background: var(--bg-soft);
}

.slash-item strong {
  font-size: 13.5px;
  color: var(--ink);
}

.slash-item em {
  font-style: normal;
  font-size: 12px;
  color: var(--muted);
}

.slash-empty,
.slash-note {
  padding: 10px;
  font-size: 12.5px;
  color: var(--muted);
}

/* 底部工具行 */
.composer-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}

.tools {
  display: flex;
  align-items: center;
  gap: 4px;
  position: relative;
  flex: 1;
  min-width: 0;
}

.release-managed {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  max-width: min(420px, 52vw);
  overflow: hidden;
  color: var(--muted);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.composer-tool {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: none;
  background: none;
  padding: 6px 10px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 12.5px;
  cursor: pointer;
  transition: all 0.12s;
}

.composer-tool:hover {
  background: var(--bg-soft);
  color: var(--ink);
}

.composer-tool.on {
  background: var(--accent-soft);
  color: var(--accent);
}

.settings-pop {
  position: absolute;
  left: 0;
  bottom: calc(100% + 10px);
  width: 300px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 14px;
  z-index: 20;
}

.settings-section {
  margin-bottom: 12px;
}

.settings-section:last-child {
  margin-bottom: 0;
}

.settings-label {
  display: block;
  font-size: 11.5px;
  color: var(--muted);
  margin-bottom: 6px;
}

.settings-options {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.settings-options button {
  padding: 5px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg);
  color: var(--ink-2);
  font-size: 12.5px;
  cursor: pointer;
  transition: all 0.12s;
}

.settings-options button:hover {
  border-color: var(--muted);
}

.settings-options button.on {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}

.kb-options {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 160px;
  overflow-y: auto;
}

.kb-option {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--ink-2);
  cursor: pointer;
  padding: 4px 6px;
  border-radius: 5px;
}

.kb-option:hover {
  background: var(--bg-soft);
}

.kb-option input {
  accent-color: var(--accent);
}

/* 发送/语音合一圆钮 */
.send {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: none;
  background: var(--accent);
  color: #fff;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s;
  flex-shrink: 0;
  padding: 0;
}

.send .ic {
  width: 16px;
  height: 16px;
  display: block;
}

.send:hover {
  background: var(--accent-2);
}

.send:disabled {
  background: var(--accent);
  opacity: 0.55;
  cursor: not-allowed;
}

/* 加载 spinner */
.send .spin {
  width: 14px;
  height: 14px;
  border-radius: 50%;
  border: 2px solid rgba(255, 255, 255, 0.35);
  border-top-color: #fff;
  animation: spin 0.7s linear infinite;
  display: block;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

/* 空输入 = 语音（中性圆钮）；转写中 = 取消（红） */
.send.is-voice {
  background: var(--bg-soft);
  color: var(--muted);
  border: 1px solid var(--border);
}

.send.is-voice:hover {
  color: var(--accent);
  border-color: var(--accent);
  background: var(--accent-soft);
}

.send.is-cancel {
  background: var(--danger-soft);
  color: var(--danger);
}

.send.is-cancel:hover {
  background: var(--danger);
  color: #fff;
}

/* 录音中：红色脉动 */
.send.is-recording {
  background: var(--danger);
  color: #fff;
  animation: pulse 1.2s ease-in-out infinite;
}

@keyframes pulse {
  0%,
  100% {
    box-shadow: 0 0 0 0 rgba(220, 38, 38, 0.35);
  }
  50% {
    box-shadow: 0 0 0 6px rgba(220, 38, 38, 0);
  }
}

.hint {
  margin: 8px 0 0;
  text-align: center;
  font-size: 11.5px;
  color: var(--muted-2);
}

/* ---------------- 反馈弹窗 ---------------- */
.feedback-modal {
  position: fixed;
  inset: 0;
  z-index: 100;
  background: rgba(0, 0, 0, 0.45);
  display: grid;
  place-items: center;
  padding: 24px;
}

.feedback-card {
  width: min(440px, 100%);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 22px;
}

.feedback-card h3 {
  margin: 0 0 6px;
  font-size: 15.5px;
}

.feedback-sub {
  margin: 0 0 14px;
  color: var(--muted);
  font-size: 12.5px;
}

.feedback-card textarea {
  max-height: none;
  overflow-y: auto;
  padding: 10px 12px;
  font-size: 13.5px;
}

.feedback-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
}

/* ---------------- Markdown 渲染 ---------------- */
.prose :deep(p) {
  margin: 0 0 10px;
}

.prose :deep(> :last-child) {
  margin-bottom: 0;
}

.prose :deep(h1),
.prose :deep(h2),
.prose :deep(h3),
.prose :deep(h4) {
  margin: 18px 0 8px;
  font-weight: 600;
  line-height: 1.4;
}

.prose :deep(h1) { font-size: 1.25rem; }
.prose :deep(h2) { font-size: 1.12rem; }
.prose :deep(h3) { font-size: 1rem; }
.prose :deep(h4) { font-size: 0.92rem; }

.prose :deep(ul),
.prose :deep(ol) {
  margin: 0 0 10px;
  padding-left: 22px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.prose :deep(a) {
  color: var(--accent);
}

.prose :deep(a:hover) {
  text-decoration: underline;
}

.prose :deep(blockquote) {
  margin: 0 0 10px;
  padding: 8px 14px;
  border-left: 3px solid var(--accent);
  background: var(--bg-alt);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  color: var(--ink-2);
}

.prose :deep(code) {
  font-family: var(--font-mono);
  font-size: 12.5px;
  background: var(--bg-soft);
  border-radius: 4px;
  padding: 1px 5px;
}

.prose :deep(table) {
  border-collapse: collapse;
  margin: 0 0 12px;
  font-size: 13px;
  width: 100%;
}

.prose :deep(th),
.prose :deep(td) {
  border: 1px solid var(--border);
  padding: 6px 10px;
  text-align: left;
}

.prose :deep(th) {
  background: var(--bg-soft);
  font-weight: 600;
}

.prose :deep(.code-block-wrap) {
  position: relative;
  margin: 0 0 12px;
}

.prose :deep(.code-block-wrap .code-lang) {
  position: absolute;
  top: 8px;
  left: 12px;
  font-size: 11px;
  color: rgba(236, 235, 232, 0.55);
  font-family: var(--font-mono);
  pointer-events: none;
}

.prose :deep(.code-block-wrap .code-copy) {
  position: absolute;
  top: 6px;
  right: 8px;
  border: none;
  background: rgba(28, 25, 23, 0.35);
  color: #e7e5e4;
  font-size: 11px;
  padding: 3px 8px;
  border-radius: 5px;
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.15s;
}

.prose :deep(.code-block-wrap:hover .code-copy) {
  opacity: 1;
}

.prose :deep(.code-block-wrap .code-copy:hover) {
  background: rgba(28, 25, 23, 0.55);
}

.prose :deep(.code-block-wrap pre) {
  padding-top: 30px;
}

.prose :deep(pre code) {
  background: none;
  padding: 0;
  font-size: 12.5px;
}

.prose :deep(hr) {
  border: none;
  border-top: 1px solid var(--border);
  margin: 14px 0;
}

.prose :deep(img) {
  max-width: 100%;
  border-radius: var(--radius-sm);
}

/* ---------------- 窄屏 ---------------- */
@media (max-width: 640px) {
  .thread-head { padding: 0 14px; }
  .column { padding: 18px 14px 12px; }
  .dock { padding: 0 14px 10px; }
  .msg.user .bubble { max-width: 92%; }
  .settings-pop { width: min(300px, calc(100vw - 60px)); }
}
</style>
