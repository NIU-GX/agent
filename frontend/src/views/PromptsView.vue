<template>
  <div class="page">
    <header class="page-head">
      <div class="head-info">
        <h1>提示词</h1>
        <p>版本管理与回退：发版后立即生效，可随时切回历史版本。</p>
      </div>
      <el-button @click="reload">刷新</el-button>
    </header>

    <div class="page-body">
      <div v-if="loading && !items.length" class="state">加载中…</div>
      <div v-else-if="!pagedItems.length" class="state">
        {{ items.length ? '当前页没有内容' : '暂无提示词' }}
      </div>

      <div v-else class="card-grid">
        <div
          v-for="item in pagedItems"
          :key="item.key"
          class="p-card"
          @click="select(item.key)"
        >
          <div class="p-card-head">
            <div class="p-icon" aria-hidden="true">P</div>
            <span class="ver">v{{ item.active_version }}</span>
          </div>
          <div class="p-name" :title="item.name">{{ item.name }}</div>
          <code class="p-key">{{ item.key }}</code>
          <p class="p-desc">{{ item.description || item.content_preview || '—' }}</p>
          <span class="p-enter">编辑 ›</span>
        </div>
      </div>
    </div>

    <footer v-if="items.length" class="page-foot">
      <el-pagination
        v-model:current-page="page"
        :page-size="PAGE_SIZE"
        :total="items.length"
        layout="total, prev, pager, next"
        background
      />
    </footer>

    <!-- 编辑/版本抽屉 -->
    <el-drawer v-model="detailOpen" size="620px" :title="detail ? detail.name : '提示词'">
      <template v-if="detail">
        <div class="detail-head">
          <code class="p-key">{{ detail.key }}</code>
          <span class="badge">当前 v{{ detail.active_version }}</span>
        </div>
        <p v-if="detail.description" class="d-desc">{{ detail.description }}</p>

        <label class="field-label">编辑正文（发布为新版本）</label>
        <textarea v-model="draft" class="editor" rows="12" spellcheck="false" />
        <div class="publish-row">
          <input v-model="changeNote" class="note-input" placeholder="变更说明（可选）" />
          <el-button type="primary" :loading="publishing" @click="publish">发布新版本</el-button>
        </div>

        <h3 class="hist-title">版本历史</h3>
        <ul class="hist">
          <li v-for="v in detail.versions" :key="v.id" class="hist-row">
            <div class="hist-meta">
              <strong>v{{ v.version }}</strong>
              <span v-if="v.is_active" class="badge is-soft">激活中</span>
              <span class="muted">{{ formatTime(v.created_at) }}</span>
              <span v-if="v.change_note" class="note">{{ v.change_note }}</span>
            </div>
            <div class="hist-actions">
              <el-button size="small" text @click="preview(v)">查看</el-button>
              <el-button
                v-if="!v.is_active"
                size="small"
                :loading="rolling === v.version"
                @click="doRollback(v.version)"
              >
                回退
              </el-button>
            </div>
          </li>
        </ul>
      </template>
    </el-drawer>

    <el-drawer v-model="drawer" :title="previewTitle" size="480px">
      <pre class="code-block">{{ previewContent }}</pre>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, ref } from 'vue'
import {
  createPromptVersion,
  fetchPrompt,
  fetchPrompts,
  rollbackPrompt,
  type PromptDetail,
  type PromptListItem,
  type PromptVersion,
} from '../api/prompts'

const PAGE_SIZE = 8

const items = ref<PromptListItem[]>([])
const detail = ref<PromptDetail | null>(null)
const selectedKey = ref('')
const detailOpen = ref(false)
const draft = ref('')
const changeNote = ref('')
const loading = ref(false)
const publishing = ref(false)
const rolling = ref<number | null>(null)
const page = ref(1)
const drawer = ref(false)
const previewContent = ref('')
const previewTitle = ref('')

const pagedItems = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return items.value.slice(start, start + PAGE_SIZE)
})

function formatTime(iso: string | null) {
  if (!iso) return ''
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

async function reload() {
  loading.value = true
  try {
    const data = await fetchPrompts()
    items.value = data.items || []
    const maxPage = Math.max(1, Math.ceil(items.value.length / PAGE_SIZE))
    if (page.value > maxPage) page.value = maxPage
    if (selectedKey.value) {
      await loadDetail(selectedKey.value)
    }
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
}

async function loadDetail(key: string) {
  try {
    detail.value = await fetchPrompt(key)
    const active = detail.value.versions.find((v) => v.is_active)
    draft.value = active?.content || detail.value.versions[0]?.content || ''
    changeNote.value = ''
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载详情失败')
  }
}

async function select(key: string) {
  selectedKey.value = key
  detailOpen.value = true
  await loadDetail(key)
}

async function publish() {
  if (!selectedKey.value || !draft.value.trim()) {
    ElMessage.warning('正文不能为空')
    return
  }
  publishing.value = true
  try {
    await createPromptVersion(selectedKey.value, {
      content: draft.value,
      change_note: changeNote.value || undefined,
      activate: true,
    })
    ElMessage.success('已发布并激活新版本')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '发布失败')
  } finally {
    publishing.value = false
  }
}

async function doRollback(version: number) {
  try {
    await ElMessageBox.confirm(
      `确认将「${selectedKey.value}」回退到 v${version}？运行中对话的下一轮请求将使用该版本。`,
      '回退确认',
      { type: 'warning', confirmButtonText: '回退', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  rolling.value = version
  try {
    const res = await rollbackPrompt(selectedKey.value, version)
    ElMessage.success(`已从 v${res.from_version} 回退到 v${res.active_version}`)
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '回退失败')
  } finally {
    rolling.value = null
  }
}

function preview(v: PromptVersion) {
  previewTitle.value = `${detail.value?.name || ''} · v${v.version}`
  previewContent.value = v.content
  drawer.value = true
}

onMounted(reload)
</script>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.page-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 0 24px;
  height: 56px;
  border-bottom: 1px solid var(--border);
}

.head-info h1 {
  font-size: 15px;
  font-weight: 600;
  margin: 0;
  line-height: 1.3;
}

.head-info p {
  margin: 0;
  font-size: 11.5px;
  color: var(--muted-2);
  line-height: 1.3;
}

.page-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 20px 24px;
}

.state {
  padding: 60px 0;
  text-align: center;
  color: var(--muted);
  font-size: 13.5px;
}

/* ---------------- 卡片网格 ---------------- */
.card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 14px;
}

.p-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg);
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.p-card:hover {
  border-color: var(--accent);
  box-shadow: var(--shadow);
}

.p-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.p-icon {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: var(--accent-soft);
  color: var(--accent);
  display: grid;
  place-items: center;
  font-size: 14px;
  font-weight: 700;
}

.ver {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--accent);
  background: var(--accent-soft);
  border-radius: 4px;
  padding: 2px 7px;
}

.p-name {
  font-size: 14.5px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.p-key {
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: var(--muted);
  width: fit-content;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.p-desc {
  margin: 0;
  color: var(--muted);
  font-size: 12.5px;
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 2.9em;
}

.p-enter {
  margin-top: auto;
  color: var(--accent);
  font-size: 12px;
  opacity: 0;
  transition: opacity 0.15s;
}

.p-card:hover .p-enter { opacity: 1; }

/* ---------------- 分页脚 ---------------- */
.page-foot {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  height: 52px;
  padding: 0 24px;
  border-top: 1px solid var(--border);
}

/* ---------------- 详情抽屉 ---------------- */
.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}

.badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  font-size: 12px;
  font-family: var(--font-mono);
  color: var(--accent);
  background: var(--accent-soft);
  border-radius: 4px;
}

.badge.is-soft {
  color: var(--ink-2);
  background: var(--bg-soft);
}

.d-desc {
  margin: 8px 0 0;
  color: var(--muted);
  font-size: 13px;
}

.field-label,
.hist-title {
  display: block;
  margin: 20px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-2);
}

.editor {
  width: 100%;
  resize: vertical;
  min-height: 200px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.55;
}

.editor:focus {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}

.publish-row {
  display: flex;
  gap: 10px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.note-input {
  flex: 1;
  min-width: 180px;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg);
  color: var(--ink);
}

.note-input:focus {
  outline: none;
  border-color: var(--accent);
}

.hist {
  list-style: none;
  margin: 0;
  padding: 0;
}

.hist-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
  padding: 12px 0;
  border-top: 1px solid var(--border-soft);
  flex-wrap: wrap;
}

.hist-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.muted {
  color: var(--muted);
  font-size: 12px;
}

.note {
  font-size: 12.5px;
  color: var(--ink-2);
}

.code-block {
  margin: 0;
  padding: 14px;
  background: var(--code-bg);
  color: var(--code-ink);
  border-radius: var(--radius);
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.6;
  overflow: auto;
  white-space: pre-wrap;
}

@media (max-width: 640px) {
  .page-head { padding: 0 14px; }
  .page-body { padding: 14px; }
  .page-foot { padding: 0 14px; }
  .card-grid { grid-template-columns: 1fr; }
}
</style>
