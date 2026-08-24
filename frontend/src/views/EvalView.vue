<template>
  <div class="page">
    <header class="page-head">
      <div class="head-info">
        <h1>评测</h1>
        <p>Retrieval / Generation / Trajectory 评测、badcase 候选审核与离线数据集回流</p>
      </div>
      <div class="head-actions">
        <el-button @click="refreshAll">刷新</el-button>
      </div>
    </header>

    <div class="seg-wrap">
      <div class="seg" role="tablist">
        <button
          v-for="t in tabs"
          :key="t.id"
          type="button"
          role="tab"
          class="seg-btn"
          :class="{ 'is-active': tab === t.id }"
          :aria-selected="tab === t.id"
          @click="switchTab(t.id)"
        >
          {{ t.label }}
          <span v-if="t.id === 'review' && pending.length" class="badge">{{ pending.length }}</span>
        </button>
      </div>
      <el-button
        v-if="tab === 'review'"
        size="small"
        :loading="reviewLoading"
        @click="refreshReview"
      >
        重新加载候选
      </el-button>
      <el-button
        v-else-if="tab === 'dataset'"
        size="small"
        :loading="datasetLoading"
        @click="loadDataset"
      >
        重新加载数据集
      </el-button>
    </div>

    <!-- 运行评测 -->
    <div v-show="tab === 'run'" class="page-body">
      <div class="run-actions">
        <el-button type="primary" :loading="running === 'retrieval'" @click="run('retrieval')">
          Retrieval
        </el-button>
        <el-button :loading="running === 'generation'" @click="run('generation')">Generation</el-button>
        <el-button :loading="running === 'trajectory'" @click="run('trajectory')">Trajectory</el-button>
      </div>

      <el-alert
        v-if="runError"
        :title="runError"
        type="error"
        show-icon
        :closable="false"
        class="run-error"
      />

      <div v-if="metrics.length" class="metrics">
        <div v-for="m in metrics" :key="m.key" class="metric">
          <span class="metric-key">{{ metricLabel(m.key) }}</span>
          <strong class="metric-val">{{ m.value }}</strong>
        </div>
      </div>

      <el-collapse v-if="details.length" class="details">
        <el-collapse-item :title="`明细（${details.length} 条）`">
          <el-table :data="details" size="small" max-height="420">
            <el-table-column
              v-for="col in detailColumns"
              :key="col"
              :prop="col"
              :label="col"
              min-width="140"
              show-overflow-tooltip
            />
          </el-table>
        </el-collapse-item>
      </el-collapse>

      <div v-if="!metrics.length && !runError" class="empty">选择一种评测后在此查看指标</div>
    </div>

    <!-- 候选审核 -->
    <div v-show="tab === 'review'" class="page-body">
      <el-table v-loading="reviewLoading" :data="pagedPending" class="review-table">
        <el-table-column label="问题" min-width="260">
          <template #default="{ row }">
            <span class="q">{{ row.question }}</span>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="sourceTag(row.source)">{{ sourceLabel(row.source) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="关联库" width="150">
          <template #default="{ row }">
            <code class="kb">{{ row.kb_id || '—' }}</code>
          </template>
        </el-table-column>
        <el-table-column label="得分" width="90">
          <template #default="{ row }">
            <span class="score">{{ (row.top_score ?? 0).toFixed(3) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="依据" min-width="200">
          <template #default="{ row }">
            <span class="reason">{{ row.reason || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="160">
          <template #default="{ row }">
            <span class="time">{{ formatTime(row.created_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="150" fixed="right">
          <template #default="{ row }">
            <el-button size="small" type="primary" :loading="acting === row.id" @click="approve(row)">
              批准
            </el-button>
            <el-button size="small" type="danger" plain :loading="acting === row.id" @click="reject(row)">
              拒绝
            </el-button>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty slim">暂无待审候选</div>
        </template>
      </el-table>
    </div>

    <!-- 数据集 -->
    <div v-show="tab === 'dataset'" class="page-body">
      <p class="ds-note">文件行 + 已批准回流案例（含溯源），评测时自动合并。</p>
      <el-table v-loading="datasetLoading" :data="pagedDataset" size="small">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-body">
              <p v-if="row.golden_chunks?.length">
                <strong>golden_chunks：</strong>
                <code v-for="(c, i) in row.golden_chunks" :key="i" class="chunk">{{ c }}</code>
              </p>
              <p v-if="row.provenance">
                <strong>溯源：</strong>
                <code class="chunk">{{ JSON.stringify(row.provenance) }}</code>
              </p>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="问题" min-width="320" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="q">{{ row.question }}</span>
          </template>
        </el-table-column>
        <el-table-column label="golden" width="100">
          <template #default="{ row }">
            <span>{{ row.golden_chunks?.length || 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="110">
          <template #default="{ row }">
            <el-tag v-if="row.provenance?.source" size="small" type="success">回流</el-tag>
            <el-tag v-else size="small" effect="plain">文件</el-tag>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty slim">数据集为空</div>
        </template>
      </el-table>
    </div>

    <footer v-if="tab !== 'run'" class="page-foot">
      <el-pagination
        v-model:current-page="activePage"
        :page-size="PAGE_SIZE"
        :total="activeTotal"
        layout="total, prev, pager, next"
        background
      />
    </footer>

    <!-- 批准对话框：确认 golden chunks -->
    <el-dialog v-model="approveOpen" title="批准候选案例" width="520px">
      <p class="approve-q">{{ approving?.question }}</p>
      <label class="field-label">golden_chunks（每行一条，可留空后补）</label>
      <el-input
        v-model="goldenText"
        type="textarea"
        :rows="4"
        placeholder="确认的正确来源块，换行分隔"
      />
      <template #footer>
        <el-button @click="approveOpen = false">取消</el-button>
        <el-button type="primary" :loading="acting !== ''" @click="confirmApprove">批准入集</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, ref, watch, type Ref } from 'vue'
import {
  approveEvalCase,
  fetchDataset,
  listEvalCases,
  rejectEvalCase,
  runEval,
  type DatasetRow,
  type EvalCase,
} from '../api/eval'

const PAGE_SIZE = 10

const tabs = [
  { id: 'run', label: '运行评测' },
  { id: 'review', label: '候选审核' },
  { id: 'dataset', label: '数据集' },
] as const

const tab = ref<(typeof tabs)[number]['id']>('run')

/* ---------- 分页（候选审核 / 数据集） ---------- */
const reviewPage = ref(1)
const datasetPage = ref(1)

const activePage = computed({
  get: () => (tab.value === 'review' ? reviewPage.value : datasetPage.value),
  set: (v: number) => {
    if (tab.value === 'review') reviewPage.value = v
    else datasetPage.value = v
  },
})

const activeTotal = computed(() =>
  tab.value === 'review' ? pending.value.length : dataset.value.length,
)

function clampPage(page: Ref<number>, total: number) {
  const maxPage = Math.max(1, Math.ceil(total / PAGE_SIZE))
  page.value = Math.min(page.value, maxPage)
}

/* ---------- 运行评测 ---------- */
const running = ref('')
const runError = ref('')
const metrics = ref<Array<{ key: string; value: string }>>([])
const lastResult = ref<Record<string, unknown> | null>(null)

const metricNameMap: Record<string, string> = {
  n: '样本数',
  hit_at_k: 'Hit@K',
  recall_at_k: 'Recall@K',
  mrr: 'MRR',
  ndcg_at_k: 'NDCG@K',
  context_precision: '上下文精确率',
  context_recall: '上下文召回率',
  faithfulness: '忠实度',
  relevancy: '相关性',
  success_rate: '成功率',
  avg_steps: '平均步数',
  tool_accuracy: '工具准确率',
  skill_accuracy: '技能准确率',
  deepeval_tool_correctness: 'DeepEval 工具正确性',
  engine: '引擎',
  kind: '类型',
}

function metricLabel(key: string) {
  return metricNameMap[key] || key
}

const details = computed<Array<Record<string, unknown>>>(() => {
  const d = lastResult.value?.details
  return Array.isArray(d) ? (d as Array<Record<string, unknown>>) : []
})

const detailColumns = computed(() => {
  if (!details.value.length) return []
  return Object.keys(details.value[0]).filter((k) => k !== 'details')
})

async function run(kind: string) {
  running.value = kind
  runError.value = ''
  try {
    const data = (await runEval(kind)) as Record<string, unknown>
    lastResult.value = data
    const skip = new Set(['kind', 'details'])
    const rows = Object.entries(data)
      .filter(([k, v]) => !skip.has(k) && (typeof v === 'number' || typeof v === 'string'))
      .map(([key, value]) => ({
        key,
        value: typeof value === 'number' ? value.toFixed(3) : String(value),
      }))
    if (typeof data.n === 'number') rows.unshift({ key: 'n', value: String(data.n) })
    metrics.value = rows
  } catch (e) {
    metrics.value = []
    lastResult.value = null
    runError.value = e instanceof Error ? e.message : '评测失败'
  } finally {
    running.value = ''
  }
}

/* ---------- 候选审核 ---------- */
const reviewLoading = ref(false)
const pending = ref<EvalCase[]>([])
const acting = ref('')

const approveOpen = ref(false)
const approving = ref<EvalCase | null>(null)
const goldenText = ref('')

const pagedPending = computed(() => {
  const start = (reviewPage.value - 1) * PAGE_SIZE
  return pending.value.slice(start, start + PAGE_SIZE)
})

function sourceLabel(source: string) {
  const map: Record<string, string> = {
    feedback: '负反馈',
    low_score: '低分',
    low_faithfulness: '低忠实',
  }
  return map[source] || source
}

function sourceTag(source: string): 'warning' | 'danger' | 'info' {
  if (source === 'low_score') return 'warning'
  if (source === 'low_faithfulness') return 'info'
  return 'danger'
}

function formatTime(iso?: string | null) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

async function refreshReview() {
  reviewLoading.value = true
  try {
    const res = await listEvalCases('pending')
    pending.value = res.items || []
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载候选失败')
  } finally {
    reviewLoading.value = false
  }
}

async function switchTab(id: (typeof tabs)[number]['id']) {
  tab.value = id
  if (id === 'review' && !pending.value.length) await refreshReview()
  if (id === 'dataset' && !dataset.value.length) await loadDataset()
}

function refreshAll() {
  if (tab.value === 'review') refreshReview()
  else if (tab.value === 'dataset') loadDataset()
}

function approve(row: EvalCase) {
  approving.value = row
  goldenText.value = (row.golden_chunks || []).join('\n')
  approveOpen.value = true
}

async function confirmApprove() {
  if (!approving.value) return
  acting.value = approving.value.id
  try {
    const chunks = goldenText.value
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean)
    await approveEvalCase(approving.value.id, chunks)
    ElMessage.success('已批准入集')
    approveOpen.value = false
    approving.value = null
    dataset.value = []
    await refreshReview()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '批准失败')
  } finally {
    acting.value = ''
  }
}

async function reject(row: EvalCase) {
  try {
    await ElMessageBox.confirm('拒绝该候选案例？', '确认', { type: 'warning' })
  } catch {
    return
  }
  acting.value = row.id
  try {
    await rejectEvalCase(row.id)
    ElMessage.success('已拒绝')
    await refreshReview()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '拒绝失败')
  } finally {
    acting.value = ''
  }
}

/* ---------- 数据集 ---------- */
const datasetLoading = ref(false)
const dataset = ref<DatasetRow[]>([])

const pagedDataset = computed(() => {
  const start = (datasetPage.value - 1) * PAGE_SIZE
  return dataset.value.slice(start, start + PAGE_SIZE)
})

async function loadDataset() {
  datasetLoading.value = true
  try {
    dataset.value = await fetchDataset()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载数据集失败')
  } finally {
    datasetLoading.value = false
  }
}

onMounted(refreshReview)

/* 数据长度变化时收敛页码（需在 pending/dataset 声明后注册） */
watch(() => pending.value.length, (n) => clampPage(reviewPage, n))
watch(() => dataset.value.length, (n) => clampPage(datasetPage, n))
</script>

<style scoped>
/* ---------------- 页面骨架 ---------------- */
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
  gap: 8px;
  flex-wrap: wrap;
}

/* ---------------- Tabs ---------------- */
.seg-wrap {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 24px;
  border-bottom: 1px solid var(--border);
}

.seg {
  display: flex;
  gap: 4px;
  background: var(--bg-soft);
  border-radius: var(--radius-sm);
  padding: 3px;
}

.seg-btn {
  appearance: none;
  border: 0;
  margin: 0;
  background: transparent;
  padding: 6px 14px;
  border-radius: 5px;
  color: var(--muted);
  font-weight: 500;
  font-family: inherit;
  font-size: 0.86rem;
  line-height: 1.2;
  cursor: pointer;
}

.seg-btn:hover {
  color: var(--ink);
}

.seg-btn.is-active {
  background: var(--bg);
  color: var(--ink);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

.badge {
  display: inline-block;
  margin-left: 6px;
  min-width: 18px;
  padding: 0 5px;
  border-radius: 9px;
  background: var(--accent);
  color: #fff;
  font-size: 0.7rem;
  line-height: 18px;
  text-align: center;
}

/* ---------------- 内容区 ---------------- */
.page-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 24px;
}

.run-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.run-error {
  margin-top: 14px;
}

.metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 16px;
}

.metric {
  min-width: 140px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-alt);
}

.metric-key {
  display: block;
  font-size: 0.72rem;
  color: var(--muted);
  margin-bottom: 4px;
}

.metric-val {
  font-size: 1.2rem;
  font-variant-numeric: tabular-nums;
}

.details {
  margin-top: 16px;
  border-top: 1px solid var(--border);
}

.review-table .q {
  font-weight: 500;
}

.review-table .kb {
  font-family: var(--font-mono);
  font-size: 0.75rem;
}

.review-table .reason,
.review-table .time {
  color: var(--muted);
  font-size: 12px;
}

.score {
  font-variant-numeric: tabular-nums;
  font-family: var(--font-mono);
}

.ds-note {
  margin: 0 0 12px;
  color: var(--muted);
  font-size: 13px;
}

.expand-body p {
  margin: 6px 0;
}

.chunk {
  display: inline-block;
  margin: 2px 6px 2px 0;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--accent-soft);
  color: var(--accent);
  font-family: var(--font-mono);
  font-size: 0.75rem;
}

.approve-q {
  margin: 0 0 4px;
  font-weight: 600;
}

.field-label {
  display: block;
  margin: 12px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-2);
}

.empty {
  padding: 64px 24px;
  text-align: center;
  color: var(--muted);
}

.empty.slim {
  padding: 32px 16px;
}

/* ---------------- 页脚分页 ---------------- */
.page-foot {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  height: 52px;
  padding: 0 24px;
  border-top: 1px solid var(--border);
}

@media (max-width: 720px) {
  .page-head,
  .seg-wrap,
  .page-foot {
    padding-left: 14px;
    padding-right: 14px;
  }

  .page-body {
    padding: 12px 14px;
  }
}
</style>
