<template>
  <div class="app" :class="{ collapsed, 'rail-open': mobileRailOpen }">
    <!-- 窄屏顶栏：汉堡 + 品牌 + 主题 -->
    <header class="mobile-bar">
      <button type="button" class="mb-btn" title="打开导航" @click="mobileRailOpen = true">
        <span aria-hidden="true">☰</span>
      </button>
      <span class="mb-title">Agent</span>
      <button
        type="button"
        class="mb-btn"
        :title="`主题：${themeLabel}（点击切换）`"
        @click="cycleTheme"
      >
        <span aria-hidden="true">{{ themeIcon }}</span>
      </button>
    </header>
    <div v-if="mobileRailOpen" class="rail-mask" @click="mobileRailOpen = false" />

    <!-- 一体化侧栏：工作台 / 会话（弹性）/ 管理；折叠成纯图标；窄屏为抽屉 -->
    <div class="rail-wrap">
      <nav class="rail" aria-label="主导航">
        <div class="rail-head">
          <div class="brand-mark" aria-hidden="true">A</div>
          <span class="brand-name">Agent</span>
        </div>

        <button type="button" class="rail-new" title="新建对话" @click="startNewChat">
          <span class="ic ic-plus" aria-hidden="true">+</span>
          <span class="rail-label">新建对话</span>
        </button>

        <div class="rail-list">
          <div class="rail-section">
            <div class="rail-section-label">工作台</div>
            <router-link
              v-for="item in workItems"
              :key="item.to"
              :to="item.to"
              class="rail-link"
              :class="{ 'is-active': isActive(item.to) }"
              @click="mobileRailOpen = false"
            >
              <span class="rail-ic ic" aria-hidden="true">{{ item.icon }}</span>
              <span class="rail-label">{{ item.label }}</span>
            </router-link>
          </div>

          <!-- 会话列表：固定于工作台与管理之间，弹性伸展、最小高度保底 -->
          <div class="rail-sessions">
            <div class="rail-sessions-head">
              <span class="rail-sessions-title">会话</span>
              <button
                type="button"
                class="sess-search-btn"
                title="搜索会话"
                @click="sessionSearch = !sessionSearch"
              >
                <span aria-hidden="true">🔍</span>
              </button>
            </div>
            <input
              v-if="sessionSearch"
              v-model="sessionQuery"
              class="sess-search-input"
              placeholder="搜索会话…"
              type="search"
            />
            <div class="rail-sessions-list">
              <p v-if="sessionsLoading" class="sess-state">加载中…</p>
              <p v-else-if="sessionsError" class="sess-state">加载失败</p>
              <p v-else-if="!filteredSessions.length" class="sess-state">
                {{ sessionQuery ? '无匹配会话' : '还没有会话' }}
              </p>
              <div
                v-for="item in filteredSessions"
                :key="item.id"
                class="sess-item"
                :class="{ active: item.id === sessionId }"
                :title="item.title || '未命名会话'"
                @click="openSession(item.id)"
              >
                <div class="sess-name">{{ item.title || '未命名会话' }}</div>
                <div class="sess-time">{{ formatRelative(item.updated_at) }}</div>
              </div>
            </div>
          </div>

          <div class="rail-section">
            <div class="rail-section-label">管理</div>
            <router-link
              v-for="item in adminItems"
              :key="item.to"
              :to="item.to"
              class="rail-link"
              :class="{ 'is-active': isActive(item.to) }"
              @click="mobileRailOpen = false"
            >
              <span class="rail-ic ic" aria-hidden="true">{{ item.icon }}</span>
              <span class="rail-label">{{ item.label }}</span>
            </router-link>
          </div>
        </div>

        <div class="rail-foot">
          <a
            class="rail-foot-link"
            :href="langfuseUrl"
            target="_blank"
            rel="noopener noreferrer"
            title="Langfuse 追踪"
          >
            <span class="rail-ic ic" aria-hidden="true">🔗</span>
            <span class="rail-foot-label">追踪</span>
          </a>
          <button
            type="button"
            class="rail-foot-link"
            :title="`主题：${themeLabel}（点击切换）`"
            @click="cycleTheme"
          >
            <span class="rail-ic ic" aria-hidden="true">{{ themeIcon }}</span>
            <span class="rail-foot-label">{{ themeLabel }}</span>
          </button>
        </div>
      </nav>

      <button
        type="button"
        class="rail-collapse"
        :title="collapsed ? '展开侧栏' : '收起侧栏'"
        @click="toggleCollapse"
      >
        <span aria-hidden="true">{{ collapsed ? '›' : '‹' }}</span>
      </button>
    </div>

    <!-- 主舞台：视图自管 topbar / page / page-foot -->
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
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  resetConversation,
  sessionId,
} from './composables/useConversation'
import {
  refreshSessions,
  rememberActiveSession,
  sessions,
  sessionsError,
  sessionsLoading,
} from './composables/useSessions'
import { effectiveTheme, setThemePreference, systemTheme, themePreference, type ThemePreference } from './state/theme'

const route = useRoute()
const router = useRouter()

const langfuseUrl = (import.meta.env.VITE_LANGFUSE_URL as string | undefined) || 'http://localhost:3000'

const workItems = [
  { to: '/platform', label: 'Agent', icon: '◈' },
  { to: '/docs', label: '知识库', icon: '📚' },
]

const adminItems = [
  { to: '/capabilities', label: '能力', icon: '⚙️' },
  { to: '/prompts', label: '提示词', icon: '✏️' },
  { to: '/eval', label: '评测', icon: '⚖️' },
  { to: '/usage', label: '用量', icon: '📊' },
]

/* ---------------- 会话区 ---------------- */
const sessionSearch = ref(false)
const sessionQuery = ref('')

const filteredSessions = computed(() => {
  const q = sessionQuery.value.trim().toLowerCase()
  if (!q) return sessions.value
  return sessions.value.filter((item) => (item.title || '').toLowerCase().includes(q))
})

function formatRelative(iso: string | null | undefined) {
  if (!iso) return ''
  const time = new Date(iso).getTime()
  if (Number.isNaN(time)) return ''
  const diff = Date.now() - time
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  const d = new Date(time)
  const sameYear = d.getFullYear() === new Date().getFullYear()
  const base = `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  return sameYear ? base : `${d.getFullYear()}-${base}`
}

function openSession(id: string) {
  mobileRailOpen.value = false
  if (sessionId.value === id) {
    if (route.path !== '/') void router.push('/')
    return
  }
  void router.push({ path: '/', query: { session: id } })
}

function startNewChat() {
  mobileRailOpen.value = false
  resetConversation()
  rememberActiveSession(null)
  if (route.query.session) void router.replace({ query: {} })
  if (route.path !== '/') void router.push('/')
}

/* ---------------- 折叠 ---------------- */
const COLLAPSE_KEY = 'agent.rail.collapsed'
const collapsed = ref(false)
try {
  collapsed.value = localStorage.getItem(COLLAPSE_KEY) === '1'
} catch {
  collapsed.value = false
}

const mobileRailOpen = ref(false)

function toggleCollapse() {
  collapsed.value = !collapsed.value
  try {
    localStorage.setItem(COLLAPSE_KEY, collapsed.value ? '1' : '0')
  } catch {
    // 存储不可用时跳过
  }
}

/* ---------------- 主题 ---------------- */
const THEME_ORDER: ThemePreference[] = ['system', 'light', 'dark']
const THEME_META: Record<ThemePreference, { label: string; icon: string }> = {
  system: { label: '自动', icon: '◐' },
  light: { label: '浅色', icon: '☀' },
  dark: { label: '深色', icon: '☾' },
}

const themeLabel = computed(() => {
  if (themePreference.value !== 'system') return THEME_META[themePreference.value].label
  return effectiveTheme() === 'dark' ? '深色' : '浅色'
})
const themeIcon = computed(() => THEME_META[themePreference.value].icon)

function cycleTheme() {
  // 按序切换，但跳过“解析结果与当前主题相同”的 system 态，保证每点一下都有可见变化
  const order = THEME_ORDER
  const idx = order.indexOf(themePreference.value)
  for (let step = 1; step <= order.length; step++) {
    const next = order[(idx + step) % order.length]
    if (next === 'system' && systemTheme() === effectiveTheme()) continue
    setThemePreference(next)
    return
  }
  setThemePreference('system')
}

/* ---------------- 其他 ---------------- */
function isActive(to: string) {
  return route.path === to || route.path.startsWith(`${to}/`)
}

onMounted(() => {
  void refreshSessions(true)
})
</script>

<style scoped>
.app {
  --rail-w: 260px;
  --rail-w-c: 60px;
  display: flex;
  height: 100%;
  overflow: hidden;
}

/* ---------------- 侧栏容器 ---------------- */
.rail-wrap {
  position: relative;
  display: flex;
  flex-direction: column;
  align-self: stretch;
  min-height: 0;
  flex-shrink: 0;
  transition: width 0.2s var(--ease);
  width: var(--rail-w);
}

.app.collapsed .rail-wrap {
  width: var(--rail-w-c);
}

.rail {
  width: 100%;
  flex: 1;
  min-height: 0;
  background: var(--bg-alt);
  border-right: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.rail-head {
  padding: 14px 16px;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 56px;
  flex-shrink: 0;
}

.brand-mark {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: var(--accent);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  font-size: 15px;
  flex-shrink: 0;
}

.brand-name {
  font-weight: 600;
  font-size: 15px;
  white-space: nowrap;
}

.rail-new {
  margin: 4px 12px 8px;
  padding: 10px 12px;
  background: var(--accent);
  color: #fff;
  border: none;
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-weight: 500;
  font-size: 13.5px;
  font-family: inherit;
  cursor: pointer;
  transition: background 0.15s;
  flex-shrink: 0;
}

.rail-new:hover { background: var(--accent-2); }
.rail-new .ic-plus { font-size: 16px; line-height: 1; }
.app.collapsed .rail-new { padding: 10px; font-size: 0; gap: 0; }
.app.collapsed .rail-new .ic-plus { font-size: 16px; }

/* 折叠态隐藏文字标签 */
.app.collapsed .rail-label,
.app.collapsed .brand-name,
.app.collapsed .rail-section-label,
.app.collapsed .rail-foot-label {
  display: none;
}

/* ---------------- 导航列表 ---------------- */
.rail-list {
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 4px 8px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  scrollbar-width: thin;
}

.rail-section { flex-shrink: 0; }

.rail-section-label {
  padding: 6px 12px;
  font-size: 11px;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.06em;
  font-weight: 600;
}

/* 会话列表：弹性伸展但有最小高度（约 5 条），窗口过矮时侧栏整体滚动 */
.rail-sessions {
  flex: 1 1 180px;
  min-height: 180px;
  display: flex;
  flex-direction: column;
  margin: 2px 0 6px;
}

.app.collapsed .rail-sessions { display: none; }

.rail-sessions-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 12px;
  flex-shrink: 0;
}

.rail-sessions-title {
  font-size: 11px;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.06em;
  font-weight: 600;
}

.sess-search-btn {
  border: none;
  background: none;
  padding: 3px;
  font-size: 12px;
  cursor: pointer;
  border-radius: 4px;
  color: var(--muted);
}

.sess-search-btn:hover { background: var(--bg-soft); color: var(--ink); }

.sess-search-input {
  width: calc(100% - 16px);
  margin: 2px 8px 6px;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  background: var(--bg);
  color: var(--ink);
  font-family: inherit;
}

.sess-search-input:focus {
  outline: none;
  border-color: var(--accent);
}

.rail-sessions-list {
  flex: 1;
  overflow-y: auto;
  padding: 0 4px;
  min-height: 0;
  scrollbar-width: thin;
}

.sess-state {
  padding: 10px 12px;
  font-size: 12px;
  color: var(--muted-2);
  margin: 0;
}

.sess-item {
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background 0.12s;
  margin-bottom: 1px;
}

.sess-item:hover { background: var(--bg-soft); }

/* 会话选中态：填充式（区别于导航链接的竖条，避免双高亮混淆） */
.sess-item.active { background: var(--accent-soft); }

.sess-name {
  font-size: 13px;
  font-weight: 450;
  color: var(--ink-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sess-item.active .sess-name { color: var(--accent); font-weight: 500; }

.sess-time {
  font-size: 11px;
  color: var(--muted-2);
  margin-top: 1px;
}

.rail-link {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  color: var(--ink-2);
  font-size: 13.5px;
  font-weight: 500;
  transition: background 0.12s;
  white-space: nowrap;
  position: relative;
}

.rail-link:hover { background: var(--bg-soft); }
.rail-link.is-active { background: var(--bg-soft); color: var(--ink); }
.rail-link.is-active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 6px;
  bottom: 6px;
  width: 3px;
  background: var(--accent);
  border-radius: 2px;
}

.rail-ic {
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  opacity: 0.85;
}

.rail-link.is-active .rail-ic { opacity: 1; }

.app.collapsed .rail-link,
.app.collapsed .rail-foot-link {
  justify-content: center;
  gap: 0;
  padding: 9px 0;
}

/* ---------------- 侧栏底部 ---------------- */
.rail-foot {
  padding: 8px;
  border-top: 1px solid var(--border);
  margin-top: auto;
  flex-shrink: 0;
}

.rail-foot-link {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  color: var(--muted);
  font-size: 13px;
  width: 100%;
  transition: background 0.12s;
  background: none;
  border: none;
  cursor: pointer;
  font-family: inherit;
}

.rail-foot-link:hover { background: var(--bg-soft); color: var(--ink-2); }

/* 折叠按钮：骑在侧栏右缘 */
.rail-collapse {
  position: absolute;
  top: 20px;
  right: -12px;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--bg);
  border: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  color: var(--muted);
  z-index: 10;
  cursor: pointer;
  transition: all 0.15s;
  padding: 0;
}

.rail-collapse:hover { color: var(--accent); border-color: var(--accent); }

/* ---------------- 主舞台 ---------------- */
.stage {
  flex: 1;
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

/* ---------------- 窄屏：顶栏 + 抽屉侧栏 ---------------- */
.mobile-bar {
  display: none;
}

.rail-mask {
  display: none;
}

@media (max-width: 860px) {
  .app {
    display: block;
    position: relative;
  }

  .mobile-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 52px;
    padding: 0 12px;
    border-bottom: 1px solid var(--border);
    background: var(--bg);
    position: relative;
    z-index: 20;
  }

  .mb-btn {
    width: 34px;
    height: 34px;
    border: none;
    background: none;
    border-radius: var(--radius-sm);
    font-size: 17px;
    color: var(--ink-2);
    cursor: pointer;
  }

  .mb-btn:hover { background: var(--bg-soft); }

  .mb-title { font-weight: 600; font-size: 15px; }

  .rail-mask {
    display: block;
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.45);
    z-index: 30;
  }

  .rail-wrap {
    position: fixed;
    top: 0;
    bottom: 0;
    left: 0;
    width: 280px;
    z-index: 40;
    transform: translateX(-100%);
    transition: transform 0.2s var(--ease);
    box-shadow: var(--shadow);
  }

  .app.rail-open .rail-wrap {
    transform: translateX(0);
  }

  /* 抽屉态不折叠 */
  .app.collapsed .rail-wrap { width: 280px; }
  .app.collapsed .rail-label,
  .app.collapsed .brand-name,
  .app.collapsed .rail-section-label,
  .app.collapsed .rail-foot-label { display: inline; }
  .app.collapsed .rail-new { padding: 10px 12px; font-size: 13.5px; gap: 8px; }
  .app.collapsed .rail-sessions { display: flex; }
  .app.collapsed .rail-link,
  .app.collapsed .rail-foot-link { justify-content: flex-start; gap: 12px; padding: 9px 12px; }

  .rail-collapse { display: none; }

  .stage {
    height: calc(100% - 52px);
  }
}
</style>
