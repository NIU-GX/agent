<template>
  <div class="page">
    <header class="page-head">
      <div class="head-info">
        <h1>知识库</h1>
        <p>按库管理文档：上传进入异步入库流水线，完成后可被检索与引用。</p>
      </div>
      <div class="head-actions">
        <el-button type="primary" @click="createKb">新建知识库</el-button>
        <el-button @click="refreshAll">刷新</el-button>
      </div>
    </header>

    <div class="page-body">
      <div v-if="kbsLoading" class="state">加载中…</div>
      <div v-else-if="kbError" class="state error">{{ kbError }}</div>
      <div v-else-if="!pagedKbs.length" class="state">
        {{ kbs.length ? '当前页没有内容' : '还没有知识库，点击右上角「新建知识库」创建。' }}
      </div>

      <div v-else class="kb-grid">
        <div
          v-for="kb in pagedKbs"
          :key="kb.id"
          class="kb-card"
          @click="openKb(kb)"
        >
          <div class="kb-card-head">
            <div class="kb-icon" aria-hidden="true"> KB </div>
            <div class="head-menu" @click.stop>
              <button type="button" class="icon-btn" title="操作" @click="openMenu(kb.id)">⋯</button>
              <div v-if="menuKbId === kb.id" class="menu-pop">
                <button type="button" class="menu-item" @click="closeMenu(); renameKb(kb)">重命名</button>
                <button type="button" class="menu-item danger" @click="closeMenu(); archiveKb(kb)">归档</button>
              </div>
            </div>
          </div>

          <div class="kb-name" :title="kb.name">{{ kb.name }}</div>

          <div class="kb-stats">
            <div class="stat">
              <span class="stat-num">{{ kb.document_count ?? 0 }}</span>
              <span class="stat-label">文档</span>
            </div>
            <div class="stat">
              <span class="stat-num">{{ formatBytes(kb.total_bytes) }}</span>
              <span class="stat-label">总大小</span>
            </div>
            <div class="stat">
              <span class="stat-num">{{ formatRelative(kb.updated_at || kb.created_at) }}</span>
              <span class="stat-label">更新</span>
            </div>
          </div>

          <div class="kb-card-foot">
            <span v-if="kb.processing" class="kb-processing">索引中 {{ kb.processing }}</span>
            <span v-else class="kb-ready">全部就绪</span>
            <span class="kb-enter">进入 ›</span>
          </div>
        </div>
      </div>
    </div>

    <footer v-if="kbs.length" class="page-foot">
      <el-pagination
        v-model:current-page="page"
        :page-size="PAGE_SIZE"
        :total="kbs.length"
        layout="total, prev, pager, next"
        background
      />
    </footer>

    <!-- 文档抽屉 -->
    <el-drawer v-model="docsOpen" :title="activeKb ? `「${activeKb.name}」文档` : '文档'" size="640px">
      <div class="drawer-head">
        <el-upload
          v-if="activeKb"
          :http-request="upload"
          :show-file-list="false"
          class="upload"
        >
          <el-button type="primary" size="small" :loading="uploading">上传文档</el-button>
        </el-upload>
        <el-button size="small" @click="refreshDocs">刷新</el-button>
      </div>
      <el-table
        v-loading="docsLoading"
        :data="docs"
        empty-text="暂无文档"
        @row-click="openLineage"
      >
        <el-table-column prop="filename" label="文件名" min-width="180" show-overflow-tooltip />
        <el-table-column label="状态" width="96">
          <template #default="{ row }">
            <el-tag :type="statusTag(row.status)" size="small" effect="light">
              {{ statusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="chunk_count" label="Chunks" width="80" />
        <el-table-column label="上传时间" width="140">
          <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="170" fixed="right">
          <template #default="{ row }">
            <el-button
              v-if="row.status === 'awaiting_review' && row.version_id"
              size="small"
              type="primary"
              @click.stop="publish(row)"
            >发布</el-button>
            <el-button size="small" @click.stop="openLineage(row)">详情</el-button>
            <el-button size="small" type="danger" @click.stop="removeDoc(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-drawer>

    <!-- 入库流水线时间轴 -->
    <el-drawer v-model="lineageOpen" title="入库流水线" size="420px">
      <div v-if="lineageLoading" class="state">加载中…</div>
      <div v-else-if="lineageError" class="state error">{{ lineageError }}</div>
      <p v-else-if="!lineage.length" class="state">尚无阶段记录（流水线未启动）。</p>
      <el-timeline v-else>
        <el-timeline-item
          v-for="stage in lineage"
          :key="stage.job_id"
          :type="stageDot(stage.status)"
          :timestamp="formatTime(stage.updated_at)"
        >
          <div class="stage-head">
            <span class="stage-name">{{ stage.stage }}</span>
            <span class="stage-status" :class="stage.status">{{ stageStatus(stage.status) }}</span>
          </div>
          <div class="stage-meta">
            <span v-if="stage.duration_ms != null">耗时 {{ stage.duration_ms }}ms</span>
            <span>尝试 {{ stage.attempt }} 次</span>
          </div>
          <p v-if="stage.error_code" class="stage-error">{{ stage.error_code }}</p>
          <p v-if="stageSummary(stage)" class="stage-stats">{{ stageSummary(stage) }}</p>
        </el-timeline-item>
      </el-timeline>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { UploadRequestOptions } from 'element-plus'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  archiveKnowledgeBase,
  createKnowledgeBase,
  deleteDocument,
  getDocumentLineage,
  listDocuments,
  listKnowledgeBases,
  publishMediaDocument,
  updateKnowledgeBase,
  uploadDocumentToKb,
  type DocumentItem,
  type KnowledgeBaseItem,
  type LineageStage,
} from '../api/documents'

const PAGE_SIZE = 8

const kbs = ref<KnowledgeBaseItem[]>([])
const kbsLoading = ref(false)
const kbError = ref('')
const page = ref(1)
const menuKbId = ref('')

const docsOpen = ref(false)
const activeKbId = ref<string | null>(null)
const docs = ref<DocumentItem[]>([])
const docsLoading = ref(false)
const uploading = ref(false)

const lineageOpen = ref(false)
const lineageLoading = ref(false)
const lineageError = ref('')
const lineage = ref<LineageStage[]>([])

const activeKb = computed(() => kbs.value.find((kb) => kb.id === activeKbId.value) || null)

const pagedKbs = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return kbs.value.slice(start, start + PAGE_SIZE)
})

watch(page, () => closeMenu())

function openMenu(id: string) {
  menuKbId.value = menuKbId.value === id ? '' : id
}

function closeMenu() {
  menuKbId.value = ''
}

function onDocClick() {
  closeMenu()
}

const STATUS_LABELS: Record<string, string> = {
  uploaded: '已上传',
  parsing: '解析中',
  chunking: '切分中',
  embedding: '向量化',
  indexing: '索引中',
  ready: '就绪',
  failed: '失败',
  tombstoned: '已删除',
  awaiting_review: '待审核',
}

function statusLabel(status: string) {
  return STATUS_LABELS[status] || status
}

function statusTag(status: string): 'success' | 'danger' | 'warning' | 'info' {
  if (status === 'ready') return 'success'
  if (status === 'failed') return 'danger'
  if (status === 'awaiting_review') return 'warning'
  return 'info'
}

function stageStatus(status: string) {
  return status === 'succeeded' ? '成功' : status === 'failed' ? '失败' : status
}

function stageDot(status: string): 'success' | 'danger' | 'primary' {
  if (status === 'succeeded') return 'success'
  if (status === 'failed') return 'danger'
  return 'primary'
}

function stageSummary(stage: LineageStage) {
  const stats = stage.stats || {}
  return Object.entries(stats)
    .slice(0, 4)
    .map(([key, value]) => `${key}=${String(value)}`)
    .join(' · ')
}

function formatTime(iso: string | null | undefined) {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString('zh-CN', { hour12: false })
}

function formatRelative(iso: string | null | undefined) {
  if (!iso) return '—'
  const time = new Date(iso).getTime()
  if (Number.isNaN(time)) return '—'
  const diff = Date.now() - time
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`
  const d = new Date(time)
  const sameYear = d.getFullYear() === new Date().getFullYear()
  const base = `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  return sameYear ? base : `${d.getFullYear()}-${base}`
}

function formatBytes(bytes?: number) {
  const size = bytes ?? 0
  if (size < 1024) return `${size} B`
  if (size < 1024 ** 2) return `${(size / 1024).toFixed(1)} KB`
  if (size < 1024 ** 3) return `${(size / 1024 ** 2).toFixed(1)} MB`
  return `${(size / 1024 ** 3).toFixed(2)} GB`
}

/* ---------------- 知识库管理 ---------------- */

async function refreshKbs() {
  kbsLoading.value = true
  kbError.value = ''
  try {
    const res = await listKnowledgeBases()
    kbs.value = res.items || []
    const maxPage = Math.max(1, Math.ceil(kbs.value.length / PAGE_SIZE))
    if (page.value > maxPage) page.value = maxPage
  } catch (error) {
    kbError.value = String(error)
  } finally {
    kbsLoading.value = false
  }
}

async function createKb() {
  let name: string
  try {
    const input = await ElMessageBox.prompt('为新知识库命名（1–256 字符）', '新建知识库', {
      confirmButtonText: '创建',
      cancelButtonText: '取消',
      inputPattern: /^.{1,256}$/,
      inputErrorMessage: '名称不能为空',
    })
    name = input.value.trim()
  } catch {
    return
  }
  if (!name) return
  try {
    const created = await createKnowledgeBase(name)
    await refreshKbs()
    page.value = Math.max(1, Math.ceil(kbs.value.length / PAGE_SIZE))
    ElMessage.success('已创建')
    openKb(created)
  } catch (error) {
    ElMessage.error(`创建失败：${error instanceof Error ? error.message : String(error)}`)
  }
}

async function renameKb(kb: KnowledgeBaseItem) {
  let name: string
  try {
    const input = await ElMessageBox.prompt('修改知识库名称', '重命名', {
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputValue: kb.name,
      inputPattern: /^.{1,256}$/,
      inputErrorMessage: '名称不能为空',
    })
    name = input.value.trim()
  } catch {
    return
  }
  if (!name || name === kb.name) return
  try {
    await updateKnowledgeBase(kb.id, name, kb.media_publish_mode || 'auto')
    await refreshKbs()
  } catch (error) {
    ElMessage.error(`重命名失败：${error instanceof Error ? error.message : String(error)}`)
  }
}

async function archiveKb(kb: KnowledgeBaseItem) {
  try {
    await ElMessageBox.confirm(
      `归档「${kb.name}」后其文档将不可检索，确定继续？`,
      '归档知识库',
      { confirmButtonText: '归档', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await archiveKnowledgeBase(kb.id)
    if (activeKbId.value === kb.id) {
      activeKbId.value = null
      docsOpen.value = false
    }
    await refreshKbs()
    await refreshDocs()
  } catch (error) {
    ElMessage.error(`归档失败：${error instanceof Error ? error.message : String(error)}`)
  }
}

function openKb(kb: KnowledgeBaseItem) {
  closeMenu()
  activeKbId.value = kb.id
  docsOpen.value = true
  void refreshDocs()
}

/* ---------------- 文档管理 ---------------- */

async function refreshDocs() {
  if (!activeKbId.value) {
    docs.value = []
    return
  }
  docsLoading.value = true
  try {
    const res = await listDocuments(activeKbId.value)
    docs.value = res.items || []
  } catch (error) {
    ElMessage.error(`文档列表加载失败：${String(error)}`)
    docs.value = []
  } finally {
    docsLoading.value = false
  }
}

async function refreshAll() {
  await Promise.all([refreshKbs(), refreshDocs()])
}

async function upload(opt: UploadRequestOptions) {
  const kbId = activeKbId.value
  if (!kbId) {
    opt.onError?.(new Error('no active kb') as never)
    return
  }
  uploading.value = true
  try {
    const data = await uploadDocumentToKb(kbId, opt.file as File)
    opt.onSuccess?.(data as never)
    ElMessage.success(`已上传「${(opt.file as File).name}」，入库处理中`)
    await Promise.all([refreshKbs(), refreshDocs()])
  } catch (error) {
    opt.onError?.(error as never)
    ElMessage.error(`上传失败：${error instanceof Error ? error.message : String(error)}`)
  } finally {
    uploading.value = false
  }
}

async function publish(row: DocumentItem) {
  if (!row.version_id) return
  try {
    await publishMediaDocument(row.version_id)
    ElMessage.success('已发布')
    await refreshDocs()
  } catch (error) {
    ElMessage.error(`发布失败：${String(error)}`)
  }
}

async function removeDoc(row: DocumentItem) {
  if (!row.version_id) return
  try {
    await ElMessageBox.confirm(
      `删除「${row.filename}」后立即不可检索，确定继续？`,
      '删除文档',
      { confirmButtonText: '删除', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await deleteDocument(row.version_id)
    ElMessage.success('已删除')
    await Promise.all([refreshKbs(), refreshDocs()])
  } catch (error) {
    ElMessage.error(`删除失败：${String(error)}`)
  }
}

/* ---------------- 流水线详情 ---------------- */

async function openLineage(row: DocumentItem) {
  if (!row.version_id) return
  lineageOpen.value = true
  lineageLoading.value = true
  lineageError.value = ''
  lineage.value = []
  try {
    const res = await getDocumentLineage(row.version_id)
    lineage.value = res.stages || []
  } catch (error) {
    lineageError.value = String(error)
  } finally {
    lineageLoading.value = false
  }
}

onMounted(async () => {
  document.addEventListener('click', onDocClick)
  await refreshKbs()
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocClick)
})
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

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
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

.state.error { color: var(--danger); }

/* ---------------- KB 卡片网格 ---------------- */
.kb-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 14px;
}

.kb-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg);
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s, transform 0.15s;
}

.kb-card:hover {
  border-color: var(--accent);
  box-shadow: var(--shadow);
}

.kb-card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
}

.kb-icon {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: var(--accent-soft);
  color: var(--accent);
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.02em;
}

.icon-btn {
  width: 26px;
  height: 26px;
  border: none;
  background: none;
  border-radius: 6px;
  color: var(--muted);
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
}

.icon-btn:hover { background: var(--bg-soft); color: var(--ink); }

.head-menu { position: relative; }

.menu-pop {
  position: absolute;
  right: 0;
  top: calc(100% + 4px);
  min-width: 120px;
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
  padding: 7px 10px;
  border: none;
  background: none;
  border-radius: 5px;
  font-size: 12.5px;
  text-align: left;
  color: var(--ink-2);
  cursor: pointer;
}

.menu-item:hover { background: var(--bg-soft); }
.menu-item.danger { color: var(--danger); }
.menu-item.danger:hover { background: var(--danger-soft); }

.kb-name {
  font-size: 14.5px;
  font-weight: 600;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.kb-stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
  padding: 10px 0;
  border-top: 1px solid var(--border-soft);
  border-bottom: 1px solid var(--border-soft);
}

.stat {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.stat-num {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.stat-label {
  font-size: 11px;
  color: var(--muted-2);
}

.kb-card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
}

.kb-processing { color: var(--warn); }
.kb-ready { color: var(--ok); }
.kb-enter { color: var(--accent); opacity: 0; transition: opacity 0.15s; }

.kb-card:hover .kb-enter { opacity: 1; }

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

/* ---------------- 抽屉 ---------------- */
.drawer-head {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-bottom: 12px;
}

.upload :deep(.el-upload) { display: inline-flex; }

:deep(.el-table__row) { cursor: pointer; }

.stage-head { display: flex; align-items: center; gap: 8px; }
.stage-name { font-weight: 600; }
.stage-status { font-size: 12px; color: var(--muted); }
.stage-status.succeeded { color: var(--ok); }
.stage-status.failed { color: var(--danger); }

.stage-meta {
  display: flex;
  gap: 10px;
  margin-top: 3px;
  color: var(--muted);
  font-size: 12px;
}

.stage-error { margin: 4px 0 0; color: var(--danger); font-size: 12.5px; }
.stage-stats { margin: 4px 0 0; color: var(--muted); font-size: 12px; }

@media (max-width: 640px) {
  .page-head { padding: 0 14px; }
  .page-body { padding: 14px; }
  .page-foot { padding: 0 14px; }
  .kb-grid { grid-template-columns: 1fr; }
}
</style>
