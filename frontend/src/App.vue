<template>
  <div class="shell" :class="{ 'is-collapsed': sidebarCollapsed }">
    <aside class="rail" :class="{ 'is-collapsed': sidebarCollapsed, 'history-open': mobileHistoryOpen }">
      <div class="rail-head">
        <button v-show="!sidebarCollapsed" type="button" class="brand" title="新对话" @click="startNewChat">
          <span class="brand-mark">A</span>
          <span v-show="!sidebarCollapsed" class="brand-text">Agent</span>
        </button>
        <button
          type="button"
          class="rail-toggle"
          :title="sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'"
          @click="toggleSidebar"
        >{{ sidebarCollapsed ? '›' : '‹' }}</button>
      </div>

      <button type="button" class="new-chat" :title="sidebarCollapsed ? '新对话' : undefined" @click="startNewChat">
        <span class="new-chat-icon" aria-hidden="true">＋</span>
        <span v-show="!sidebarCollapsed">新对话</span>
      </button>

      <button type="button" class="mobile-history-toggle" @click="toggleMobileHistory">
        {{ mobileHistoryOpen ? '收起历史' : '历史会话' }}
      </button>
      <button type="button" class="mobile-workbench-toggle" @click="toggleMobileWorkbench">
        {{ mobileWorkbenchOpen ? '收起工作台' : '工作台' }}
      </button>

      <section class="history" :aria-label="`历史会话，共 ${chatHistory.length} 条`">
        <div class="history-head">
          <span>历史会话</span>
          <span v-if="chatHistory.length" class="history-count">{{ chatHistory.length }}</span>
        </div>
        <div v-if="chatHistory.length" class="history-list">
          <button
            v-for="item in chatHistory"
            :key="item.sessionId"
            type="button"
            class="history-item"
            :class="{ 'is-active': item.sessionId === activeSessionId }"
            :title="item.title"
            @click="openHistory(item.sessionId)"
          >
            <span class="history-title">{{ item.title }}</span>
            <time>{{ formatHistoryTime(item.updatedAt) }}</time>
          </button>
        </div>
        <p v-else class="history-empty">开始一次对话后，它会出现在这里。</p>
      </section>

      <section class="workbench" :class="{ 'is-open': workbenchOpen, 'mobile-open': mobileWorkbenchOpen }">
        <button type="button" class="workbench-trigger" title="打开工作台" @click="toggleWorkbench">
          <span class="workbench-icon" aria-hidden="true">▦</span>
          <span v-show="!sidebarCollapsed">工作台</span>
          <span v-show="!sidebarCollapsed" class="workbench-caret" aria-hidden="true">{{ workbenchOpen ? '⌃' : '⌄' }}</span>
        </button>
        <nav class="workbench-links" aria-label="工作台">
          <router-link v-for="item in workbenchLinks" :key="item.to" :to="item.to" :class="{ 'is-active': isActive(item.to) }" @click="closeWorkbench">
            <span>{{ item.label }}</span><small>{{ item.hint }}</small>
          </router-link>
          <a :href="langfuseUrl" target="_blank" rel="noopener noreferrer" @click="closeWorkbench">
            <span>追踪</span><small>Langfuse</small>
          </a>
        </nav>
      </section>

      <div class="rail-foot" v-show="!sidebarCollapsed">
        <span class="dot" />
        <span>Agent Platform</span>
      </div>
    </aside>
    <main class="stage">
      <router-view v-slot="{ Component }">
        <keep-alive>
          <component :is="Component" />
        </keep-alive>
      </router-view>
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { chatHistory, requestNewChat } from './state/chatHistory'

const SIDEBAR_STORAGE_KEY = 'agent.sidebar.collapsed'
const route = useRoute()
const router = useRouter()
const sidebarCollapsed = ref(localStorage.getItem(SIDEBAR_STORAGE_KEY) === 'true')
const mobileHistoryOpen = ref(false)
const mobileWorkbenchOpen = ref(false)
const workbenchOpen = ref(false)
const activeSessionId = computed(() => (typeof route.query.session === 'string' ? route.query.session : ''))
const langfuseUrl = (import.meta.env.VITE_LANGFUSE_URL as string | undefined) || 'http://localhost:3000'
const workbenchLinks = [
  { to: '/capabilities', label: '能力', hint: 'CRUD' },
  { to: '/prompts', label: '提示词', hint: 'Prompts' },
  { to: '/docs', label: '知识库', hint: 'Docs' },
  { to: '/eval', label: '评测', hint: 'Eval' },
  { to: '/usage', label: '用量', hint: 'Usage' },
]

watch(sidebarCollapsed, (value) => {
  localStorage.setItem(SIDEBAR_STORAGE_KEY, String(value))
})

function toggleSidebar() {
  sidebarCollapsed.value = !sidebarCollapsed.value
  mobileHistoryOpen.value = false
  mobileWorkbenchOpen.value = false
  if (sidebarCollapsed.value) workbenchOpen.value = false
}

function startNewChat() {
  mobileHistoryOpen.value = false
  mobileWorkbenchOpen.value = false
  requestNewChat()
  void router.push({ path: '/', query: {} })
}

function openHistory(sessionId: string) {
  mobileHistoryOpen.value = false
  mobileWorkbenchOpen.value = false
  void router.push({ path: '/', query: { session: sessionId } })
}

function toggleMobileHistory() {
  mobileHistoryOpen.value = !mobileHistoryOpen.value
  if (mobileHistoryOpen.value) mobileWorkbenchOpen.value = false
}

function toggleMobileWorkbench() {
  mobileWorkbenchOpen.value = !mobileWorkbenchOpen.value
  if (mobileWorkbenchOpen.value) mobileHistoryOpen.value = false
}

function toggleWorkbench() {
  if (sidebarCollapsed.value) {
    sidebarCollapsed.value = false
    workbenchOpen.value = true
    return
  }
  workbenchOpen.value = !workbenchOpen.value
}

function closeWorkbench() {
  workbenchOpen.value = false
  mobileWorkbenchOpen.value = false
}

function isActive(to: string) {
  return route.path === to || route.path.startsWith(`${to}/`)
}

function formatHistoryTime(timestamp: number) {
  const date = new Date(timestamp)
  const now = new Date()
  if (date.toDateString() === now.toDateString()) {
    return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
  }
  return `${date.getMonth() + 1}/${date.getDate()}`
}
</script>

<style scoped>
.shell {
  --rail-width: 264px;
  display: grid;
  grid-template-columns: var(--rail-width) minmax(0, 1fr);
  height: 100%;
  max-height: 100%;
  transition: grid-template-columns 180ms var(--ease);
}

.shell.is-collapsed { --rail-width: 72px; }

.rail {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100%;
  padding: 18px 12px 16px;
  border-right: 1px solid var(--line);
  background: rgba(252, 252, 251, 0.84);
  transition: padding 180ms var(--ease);
}

.rail.is-collapsed { padding-inline: 10px; }

.rail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 42px;
  margin-bottom: 18px;
}

.brand,
.rail-toggle,
.new-chat,
.mobile-history-toggle,
.history-item {
  border: 0;
  color: var(--ink);
  font: inherit;
  cursor: pointer;
}

.brand {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 10px;
  padding: 0;
  background: transparent;
  text-align: left;
}

.brand-mark {
  display: grid;
  width: 38px;
  height: 38px;
  flex: 0 0 38px;
  place-items: center;
  border-radius: 8px;
  background: var(--ink);
  color: #f7f7f5;
  font-family: var(--font-display);
  font-size: 1.18rem;
  font-weight: 600;
}

.brand-text {
  overflow: hidden;
  font-family: var(--font-display);
  font-size: 1.18rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rail-toggle {
  display: grid;
  width: 28px;
  height: 28px;
  flex: 0 0 28px;
  place-items: center;
  border-radius: 5px;
  background: transparent;
  color: var(--muted);
  font-family: Arial, sans-serif;
  font-size: 1.45rem;
  line-height: 1;
}

.rail-toggle:hover { background: rgba(28, 25, 23, 0.06); color: var(--ink); }
.rail.is-collapsed .rail-head { justify-content: center; }
.rail.is-collapsed .rail-toggle { width: 38px; height: 38px; flex-basis: 38px; border: 1px solid var(--line); background: var(--surface); box-shadow: var(--shadow-soft); }

.new-chat {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 40px;
  gap: 8px;
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: 6px;
  background: var(--surface);
  font-size: 0.9rem;
  font-weight: 600;
  transition: border-color 150ms ease, background 150ms ease;
}

.new-chat:hover { border-color: var(--accent); background: var(--accent-wash); }
.new-chat-icon { font-size: 1.18rem; font-weight: 400; line-height: 1; }
.rail.is-collapsed .new-chat { width: 42px; min-height: 42px; padding: 0; margin: 0 auto; }

.history {
  display: flex;
  flex: 1;
  min-height: 0;
  flex-direction: column;
  margin-top: 22px;
}

.history-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 8px 9px;
  color: var(--muted);
  font-size: 0.72rem;
  font-weight: 600;
  letter-spacing: 0.06em;
}

.history-count {
  display: grid;
  min-width: 18px;
  height: 18px;
  place-items: center;
  border-radius: 9px;
  background: rgba(28, 25, 23, 0.06);
  color: var(--muted);
  font-size: 0.66rem;
  letter-spacing: 0;
}

.history-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  overflow: auto;
  padding: 1px 0;
}

.history-item {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 8px;
  border-radius: 5px;
  background: transparent;
  color: var(--ink-soft);
  text-align: left;
}

.history-item:hover { background: rgba(28, 25, 23, 0.045); color: var(--ink); }
.history-item.is-active { background: var(--accent-wash); color: var(--accent); }
.history-title { overflow: hidden; font-size: 0.82rem; line-height: 1.35; text-overflow: ellipsis; white-space: nowrap; }
.history-item time { flex: 0 0 auto; color: var(--muted); font-size: 0.68rem; }
.history-empty { margin: 0; padding: 8px; color: var(--muted); font-size: 0.78rem; line-height: 1.55; }

.rail-foot {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 14px 8px 1px;
  color: var(--muted);
  font-size: 0.72rem;
  letter-spacing: 0.04em;
}

.dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); opacity: 0.7; }
.mobile-history-toggle,
.mobile-workbench-toggle { display: none; }
.rail.is-collapsed .history { display: none; }

.workbench {
  position: relative;
  flex: 0 0 auto;
  margin-top: auto;
  padding-top: 12px;
  border-top: 1px solid rgba(221, 217, 211, 0.8);
}

.workbench-trigger {
  display: flex;
  width: 100%;
  min-height: 38px;
  align-items: center;
  gap: 9px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ink-soft);
  cursor: pointer;
  font: inherit;
  font-size: 0.83rem;
  font-weight: 600;
  padding: 0 9px;
  text-align: left;
}

.workbench-trigger:hover { background: rgba(28, 25, 23, 0.045); color: var(--ink); }
.workbench-icon { display: grid; width: 18px; flex: 0 0 18px; place-items: center; font-size: 1rem; }
.workbench-caret { margin-left: auto; color: var(--muted); font-size: 0.8rem; }

.workbench-links {
  display: none;
  grid-template-columns: 1fr 1fr;
  gap: 3px;
  margin-top: 6px;
}

.workbench.is-open .workbench-links { display: grid; }

.workbench-links a {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  padding: 8px;
  border-radius: 5px;
  color: var(--ink-soft);
  font-size: 0.78rem;
}

.workbench-links a:hover { background: rgba(28, 25, 23, 0.045); }
.workbench-links a.is-active { background: var(--accent-wash); color: var(--accent); }
.workbench-links small { overflow: hidden; color: var(--muted); font-size: 0.63rem; text-overflow: ellipsis; white-space: nowrap; }

.rail.is-collapsed .workbench { margin-top: auto; padding-top: 12px; }
.rail.is-collapsed .workbench-trigger { width: 42px; height: 42px; min-height: 42px; justify-content: center; margin: 0 auto; padding: 0; border: 1px solid var(--line); background: var(--surface); }
.rail.is-collapsed .workbench-links { display: none; }

.stage {
  min-width: 0;
  height: 100%;
  overflow: auto;
  padding: var(--stage-pad-y) var(--stage-pad-x);
  scrollbar-gutter: stable;
}

@media (max-width: 860px) {
  .shell,
  .shell.is-collapsed {
    grid-template-columns: 1fr;
    grid-template-rows: auto minmax(0, 1fr);
  }
  .rail,
  .rail.is-collapsed {
    display: grid;
    grid-template-columns: auto auto 1fr auto;
    align-items: center;
    gap: 10px;
    height: auto;
    padding: 10px 14px;
    border-right: none;
    border-bottom: 1px solid var(--line);
  }
  .rail-head { display: contents; margin: 0; min-height: 0; }
  .brand-mark { width: 34px; height: 34px; flex-basis: 34px; font-size: 1rem; }
  .brand-text { display: none !important; }
  .rail-toggle { display: none; }
  .rail.is-collapsed .rail-toggle { position: static; }
  .new-chat,
  .rail.is-collapsed .new-chat { width: auto; min-height: 34px; margin: 0; padding: 0 10px; font-size: 0.8rem; }
  .new-chat > span:last-child { display: inline !important; }
  .new-chat-icon { font-size: 1rem; }
  .mobile-history-toggle,
  .mobile-workbench-toggle { display: block; padding: 7px 0; border: 0; background: transparent; color: var(--muted); font: inherit; font-size: 0.8rem; white-space: nowrap; }
  .mobile-workbench-toggle { justify-self: end; }
  .history,
  .rail.is-collapsed .history {
    position: absolute;
    z-index: 10;
    top: 100%;
    right: 0;
    left: 0;
    display: none;
    max-height: min(55vh, 420px);
    margin: 0;
    padding: 14px;
    border-bottom: 1px solid var(--line);
    background: var(--surface);
    box-shadow: 0 12px 24px rgba(28, 25, 23, 0.12);
  }
  .rail.history-open .history { display: flex; }
  .history-list { max-height: 320px; }
  .workbench,
  .rail.is-collapsed .workbench {
    position: absolute;
    z-index: 10;
    top: 100%;
    right: 0;
    left: 0;
    display: none;
    max-height: min(55vh, 420px);
    margin: 0;
    padding: 14px;
    border-top: 0;
    border-bottom: 1px solid var(--line);
    background: var(--surface);
    box-shadow: 0 12px 24px rgba(28, 25, 23, 0.12);
  }
  .workbench.mobile-open { display: block; }
  .workbench-trigger { display: none; }
  .workbench-links,
  .workbench.is-open .workbench-links { display: grid; max-height: 320px; overflow: auto; }
  .rail-foot { display: none !important; }
}
</style>
