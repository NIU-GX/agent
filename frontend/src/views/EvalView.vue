<template>
  <div class="page">
    <header class="page-head">
      <div class="head-info">
        <h1>评测</h1>
        <p>概览 · 运行历史 · 评测执行 · 数据集治理 · badcase 回流审核</p>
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
          <span v-if="t.id === 'review' && pendingCount" class="badge">{{ pendingCount }}</span>
        </button>
      </div>

      <div class="seg-side">
        <template v-if="tab === 'history'">
          <el-select v-model="historyKind" size="small" style="width: 130px" @change="loadRuns">
            <el-option label="全部 kind" value="" />
            <el-option v-for="k in KINDS" :key="k" :label="k" :value="k" />
          </el-select>
        </template>
        <template v-else-if="tab === 'review'">
          <el-radio-group v-model="reviewStatus" size="small" @change="refreshReview">
            <el-radio-button value="pending">待审</el-radio-button>
            <el-radio-button value="approved">已批准</el-radio-button>
            <el-radio-button value="rejected">已拒绝</el-radio-button>
          </el-radio-group>
        </template>
      </div>
    </div>

    <!-- ============ 概览 ============ -->
    <div v-show="tab === 'overview'" class="page-body">
      <div class="ov-grid">
        <div v-for="card in overviewCards" :key="card.kind" class="ov-card">
          <div class="ov-head">
            <span class="kind-tag" :data-kind="card.kind">{{ card.kind }}</span>
            <span class="metric-key">{{ metricLabel(card.metricKey) }}</span>
          </div>
          <strong class="ov-val">{{ card.value != null ? card.value.toFixed(3) : '—' }}</strong>
          <svg v-if="card.points.length > 1" class="spark" viewBox="0 0 100 28" preserveAspectRatio="none">
            <polyline :points="card.spark" fill="none" stroke="currentColor" stroke-width="2" />
          </svg>
          <div class="ov-foot">
            <span>{{ card.caseLabel }}</span>
            <span v-if="card.baseline" class="baseline-tag">基线</span>
          </div>
        </div>
      </div>

      <h3 class="sec-title">badcase 回流漏斗</h3>
      <div class="funnel">
        <div class="funnel-step">
          <strong>{{ funnel.candidates }}</strong><span>归集候选</span>
        </div>
        <span class="funnel-arrow">→</span>
        <div class="funnel-step">
          <strong>{{ funnel.pending }}</strong><span>待审</span>
        </div>
        <span class="funnel-arrow">→</span>
        <div class="funnel-step ok">
          <strong>{{ funnel.approved }}</strong><span>已入集</span>
        </div>
        <span class="funnel-arrow">→</span>
        <div class="funnel-step bad">
          <strong>{{ funnel.rejected }}</strong><span>已拒绝</span>
        </div>
      </div>

      <h3 class="sec-title">在线评测（抽样 judge）</h3>
      <div v-if="online" class="online-line">
        <span>当前窗口样本 {{ online.current_count }} · 相关性 {{ fmt(online.current?.relevancy) }} · 质量 {{ fmt(online.current?.overall_norm) }}</span>
        <el-tag :type="online.regressed ? 'danger' : 'success'" size="small">
          {{ online.regressed ? `漂移：${(online.regressed_metrics || []).join('、')}` : '平稳' }}
        </el-tag>
      </div>
      <div v-else class="empty slim">暂无在线评测数据</div>
    </div>

    <!-- ============ 运行历史 ============ -->
    <div v-show="tab === 'history'" class="page-body">
      <el-table v-loading="runsLoading" :data="pagedRuns" size="small" @row-click="openRunDetail">
        <el-table-column label="时间" width="160">
          <template #default="{ row }"><span class="time">{{ formatTime(row.created_at) }}</span></template>
        </el-table-column>
        <el-table-column label="类型" width="110">
          <template #default="{ row }">
            <span class="kind-tag" :data-kind="row.kind">{{ row.kind }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="trigger" label="触发" width="90" />
        <el-table-column label="数据集" min-width="150" show-overflow-tooltip>
          <template #default="{ row }"><code class="mono">{{ datasetRefLabel(row) }}</code></template>
        </el-table-column>
        <el-table-column label="主指标" width="120">
          <template #default="{ row }">{{ primaryScore(row) }}</template>
        </el-table-column>
        <el-table-column prop="case_count" label="案例" width="70" />
        <el-table-column label="耗时" width="90">
          <template #default="{ row }">{{ fmtDuration(row.duration_ms) }}</template>
        </el-table-column>
        <el-table-column label="标记" width="80">
          <template #default="{ row }">
            <el-tag v-if="row.is_baseline" type="warning" size="small">基线</el-tag>
          </template>
        </el-table-column>
        <template #empty><div class="empty slim">暂无运行记录——先到「运行评测」跑一次</div></template>
      </el-table>
      <footer class="page-foot" v-if="runs.length > PAGE_SIZE">
        <el-pagination
          v-model:current-page="runsPage"
          :page-size="PAGE_SIZE"
          :total="runs.length"
          layout="total, prev, pager, next"
          background
        />
      </footer>
    </div>

    <!-- ============ 运行评测 ============ -->
    <div v-show="tab === 'run'" class="page-body">
      <div class="run-actions">
        <el-button type="primary" :loading="running === 'retrieval'" @click="run('retrieval')">
          Retrieval · rag_qa
        </el-button>
        <el-button :loading="running === 'generation'" @click="run('generation')">
          Generation · rag_qa
        </el-button>
        <el-button :loading="running === 'trajectory'" @click="run('trajectory')">
          Trajectory · agent_tasks
        </el-button>
        <el-button :loading="running === 'safety'" type="warning" plain @click="run('safety')">
          Safety · 全部安全集
        </el-button>
      </div>

      <el-alert v-if="runError" :title="runError" type="error" show-icon :closable="false" class="run-error" />

      <el-alert
        class="run-error"
        type="info"
        :closable="false"
        title="Live 说明：评测走真实链路（检索含 LLM 改写与重排，trajectory 会真实运行 agent）。数据集扩充后 retrieval 约 37 次串行→并发检索，耗时数分钟属正常；按钮转圈期间可在 API 日志看到逐题进度。"
      />

      <el-alert
        v-if="lastRunId"
        :title="`已入库 run_id：${lastRunId}`"
        type="success"
        :closable="true"
        class="run-error"
        @close="lastRunId = ''"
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
              :label="metricLabel(col)"
              min-width="150"
              show-overflow-tooltip
            >
              <template #default="{ row }">{{ fmtCell(row[col]) }}</template>
            </el-table-column>
          </el-table>
        </el-collapse-item>
      </el-collapse>

      <div v-if="!metrics.length && !runError" class="empty">选择一种评测后在此查看指标；结果自动入库可在「运行历史」回溯</div>
    </div>

    <!-- ============ 数据集实体 ============ -->
    <div v-show="tab === 'datasets'" class="page-body">
      <p class="ds-note">评测包中的全部数据集都会自动同步，展开即可查看对应案例。</p>
      <div v-if="!dsLoading && datasets.length" class="ds-summary">
        已同步 {{ datasets.length }} 个数据集 · 共 {{ datasetCaseTotal }} 条案例
      </div>
      <el-alert v-if="dsError" :title="dsError" type="error" show-icon :closable="false" />
      <div v-loading="dsLoading" class="dataset-list">
        <el-collapse v-if="datasets.length" v-model="expandedDatasetIds" @change="onDatasetExpand">
          <el-collapse-item v-for="ds in datasets" :key="ds.id" :name="ds.id">
            <template #title>
              <div class="ds-collapse-title">
                <strong>{{ ds.name }}</strong>
                <span class="ds-title-meta">{{ ds.case_count }} 案例 · v{{ ds.latest_version }}</span>
              </div>
            </template>
            <div v-if="ds.description || ds.tags?.length" class="ds-panel-head">
              <p v-if="ds.description" class="ds-description">{{ ds.description }}</p>
              <div class="ds-tags">
                <el-tag v-for="t in ds.tags" :key="t" size="small" type="info">#{{ t }}</el-tag>
              </div>
            </div>
            <el-table v-if="entityCases[ds.id]" :data="entityCases[ds.id]" size="small" max-height="460">
              <el-table-column type="expand">
                <template #default="{ row }">
                  <div class="expand-body">
                    <p v-if="row.golden_doc_ids?.length">
                      <strong>黄金文档：</strong>
                      <code v-for="(d, i) in row.golden_doc_ids" :key="i" class="chunk">{{ d }}</code>
                    </p>
                    <p v-if="row.golden_chunks?.length">
                      <strong>锚点：</strong>
                      <code v-for="(c, i) in row.golden_chunks" :key="i" class="chunk">{{ c }}</code>
                    </p>
                    <p v-if="row.query_variants?.length">
                      <strong>变体问法：</strong>
                      <span v-for="(v, i) in row.query_variants" :key="i" class="variant">{{ v }}</span>
                    </p>
                    <p v-if="row.provenance && Object.keys(row.provenance).length">
                      <strong>溯源：</strong>
                      <code class="chunk">{{ JSON.stringify(row.provenance) }}</code>
                    </p>
                    <p v-if="row.extra && Object.keys(row.extra).length">
                      <strong>评测字段：</strong>
                      <code class="chunk">{{ JSON.stringify(row.extra) }}</code>
                    </p>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="问题" min-width="320" show-overflow-tooltip>
                <template #default="{ row }">{{ row.question }}</template>
              </el-table-column>
              <el-table-column label="来源" width="90">
                <template #default="{ row }">
                  <el-tag v-if="row.provenance?.source" size="small" type="success">回流</el-tag>
                  <el-tag v-else size="small" effect="plain">内置</el-tag>
                </template>
              </el-table-column>
              <template #empty><div class="empty slim">该数据集暂无案例</div></template>
            </el-table>
            <div v-else class="empty slim ds-cases-loading">
              {{ casesLoading === ds.id ? '加载案例中…' : '展开数据集以加载案例' }}
            </div>
          </el-collapse-item>
        </el-collapse>
        <div v-if="!datasets.length && !dsLoading" class="empty slim">
          暂无可用数据集实体，请检查后端数据集目录
        </div>
      </div>
    </div>

    <!-- ============ 候选审核 ============ -->
    <div v-show="tab === 'review'" class="page-body">
      <div v-if="sourceStats" class="src-stats">来源：{{ sourceStats }}</div>
      <el-table v-loading="reviewLoading" :data="pagedPending" class="review-table">
        <el-table-column label="问题" min-width="260">
          <template #default="{ row }"><span class="q">{{ row.question }}</span></template>
        </el-table-column>
        <el-table-column label="来源" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="sourceTag(row.source)">{{ sourceLabel(row.source) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="关联库" width="150">
          <template #default="{ row }"><code class="kb">{{ row.kb_id || '—' }}</code></template>
        </el-table-column>
        <el-table-column label="得分" width="90">
          <template #default="{ row }"><span class="score">{{ (row.top_score ?? 0).toFixed(3) }}</span></template>
        </el-table-column>
        <el-table-column label="依据" min-width="180" show-overflow-tooltip>
          <template #default="{ row }"><span class="reason">{{ row.reason || '—' }}</span></template>
        </el-table-column>
        <el-table-column label="时间" width="160">
          <template #default="{ row }"><span class="time">{{ formatTime(row.created_at) }}</span></template>
        </el-table-column>
        <el-table-column v-if="reviewStatus === 'pending'" label="操作" width="150" fixed="right">
          <template #default="{ row }">
            <el-button size="small" type="primary" :loading="acting === row.id" @click="approve(row)">批准</el-button>
            <el-button size="small" type="danger" plain :loading="acting === row.id" @click="reject(row)">拒绝</el-button>
          </template>
        </el-table-column>
        <template #empty><div class="empty slim">暂无{{ statusLabel }}候选</div></template>
      </el-table>
    </div>

    <footer v-if="tab === 'review'" class="page-foot">
      <el-pagination
        v-model:current-page="reviewPage"
        :page-size="PAGE_SIZE"
        :total="pending.length"
        layout="total, prev, pager, next"
        background
      />
    </footer>

    <!-- 运行详情抽屉 -->
    <el-drawer v-model="drawerOpen" :title="`运行详情 · ${drawerRun?.kind ?? ''}`" size="55%">
      <template v-if="drawerRun">
        <div class="drawer-meta">
          <el-tag size="small">{{ drawerRun.trigger }}</el-tag>
          <el-tag v-if="drawerRun.is_baseline" type="warning" size="small">基线</el-tag>
          <code class="mono">{{ datasetRefLabel(drawerRun) }}</code>
          <span class="time">{{ formatTime(drawerRun.created_at) }}</span>
        </div>
        <div class="metrics" style="margin-top: 12px">
          <div v-for="(v, k) in drawerRun.metrics" :key="k" class="metric">
            <span class="metric-key">{{ metricLabel(String(k)) }}</span>
            <strong class="metric-val">{{ typeof v === 'number' ? v.toFixed(3) : v }}</strong>
          </div>
        </div>

        <div class="drawer-actions">
          <el-button size="small" :disabled="!!drawerRun.is_baseline" @click="baselineFromDrawer">设为该类型基线</el-button>
          <el-button size="small" type="primary" plain :loading="comparing" @click="compareFromDrawer">
            对比当前基线
          </el-button>
        </div>

        <el-alert
          v-if="compareReport"
          :title="compareTitle"
          :type="compareReport.verdict === 'regressed' ? 'error' : 'success'"
          :closable="false"
          style="margin-top: 12px"
        >
          <div v-if="compareReport.regressed_metrics?.length">
            劣化指标：{{ compareReport.regressed_metrics.map((m) => metricLabel(m)).join('、') }}
          </div>
          <div v-if="compareReport.case_pairs?.degraded_count">
            劣化案例 {{ compareReport.case_pairs.degraded_count }} 个：
            <ul class="degraded-list">
              <li v-for="d in (compareReport.case_pairs.degraded || []).slice(0, 5)" :key="d.question">
                {{ d.question }}（{{ d.base?.score ?? '—' }} → {{ d.target?.score ?? '—' }}）
              </li>
            </ul>
          </div>
        </el-alert>

        <el-collapse class="details" style="margin-top: 12px">
          <el-collapse-item title="配置快照">
            <pre class="config-pre">{{ JSON.stringify(drawerRun.config || {}, null, 2) }}</pre>
          </el-collapse-item>
        </el-collapse>

        <h4 class="sec-title">逐案例明细（{{ runDetails.length }}）</h4>
        <el-table :data="pagedDetails" size="small" max-height="420">
          <el-table-column type="expand">
            <template #default="{ row }">
              <div class="expand-body">
                <p v-for="(line, i) in summarizeOutput(row.output)" :key="i" class="evi-line">{{ line }}</p>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="问题" min-width="240" show-overflow-tooltip>
            <template #default="{ row }">{{ row.question }}</template>
          </el-table-column>
          <el-table-column
            v-for="column in historicalDetailColumns"
            :key="column.key"
            :label="column.label"
            :width="column.width"
            :min-width="column.minWidth"
            :show-overflow-tooltip="column.showOverflow"
          >
            <template #default="{ row }">{{ formatHistoricalDetail(row, column.key) }}</template>
          </el-table-column>
        </el-table>
        <el-pagination
          v-if="runDetails.length > PAGE_SIZE"
          v-model:current-page="detailPage"
          :page-size="PAGE_SIZE"
          :total="runDetails.length"
          layout="prev, pager, next"
          background
          style="margin-top: 10px; justify-content: flex-end"
        />
      </template>
    </el-drawer>

    <!-- 批准对话框：确认 golden chunks -->
    <el-dialog v-model="approveOpen" title="批准候选案例" width="520px">
      <p class="approve-q">{{ approving?.question }}</p>
      <label class="field-label">golden_chunks（每行一条，可留空后补）</label>
      <el-input v-model="goldenText" type="textarea" :rows="4" placeholder="确认的正确来源块，换行分隔" />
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
  compareEvalRuns,
  getEvalRun,
  listDatasetCases,
  listDatasetEntities,
  listEvalCases,
  listEvalRuns,
  markEvalBaseline,
  rejectEvalCase,
  runEval,
  type CompareReport,
  type DatasetCaseRow,
  type DatasetEntity,
  type EvalCase,
  type EvalRunDetail,
  type EvalRun,
} from '../api/eval'
import { apiGet } from '../api/http'

type OnlineDrift = {
  current?: Record<string, number>
  previous?: Record<string, number>
  current_count?: number
  regressed?: boolean
  regressed_metrics?: string[]
}

const PAGE_SIZE = 10
const KINDS = ['retrieval', 'generation', 'trajectory', 'safety'] as const
const PRIMARY_METRIC: Record<string, string> = {
  retrieval: 'hit_at_k',
  generation: 'faithfulness',
  trajectory: 'success_rate',
  safety: 'pass_rate',
}
const RUN_DATASETS: Record<string, string> = {
  retrieval: 'rag_qa.jsonl',
  generation: 'rag_qa.jsonl',
  trajectory: 'agent_tasks.jsonl',
  safety: 'safety_all.jsonl',
}

type TabId = 'overview' | 'history' | 'run' | 'datasets' | 'review'
const tabs = [
  { id: 'overview', label: '概览' },
  { id: 'history', label: '运行历史' },
  { id: 'run', label: '运行评测' },
  { id: 'datasets', label: '数据集' },
  { id: 'review', label: '候选审核' },
] as const
const tab = ref<TabId>('overview')

/* ---------- 分页通用 ---------- */
function clamp(page: Ref<number>, total: number) {
  page.value = Math.min(page.value, Math.max(1, Math.ceil(total / PAGE_SIZE)))
}

/* ---------- 概览与运行历史（共享运行列表） ---------- */
const runs = ref<EvalRun[]>([])
const runsLoading = ref(false)
const runsPage = ref(1)
const historyKind = ref('')
const online = ref<OnlineDrift | null>(null)

const pending = ref<EvalCase[]>([])
const allCases = ref<EvalCase[]>([])
const pendingCount = computed(() => pending.value.length)

const pagedRuns = computed(() => {
  const start = (runsPage.value - 1) * PAGE_SIZE
  return runs.value.slice(start, start + PAGE_SIZE)
})

async function loadRuns() {
  runsLoading.value = true
  try {
    const res = await listEvalRuns(historyKind.value, 100)
    runs.value = res.items || []
    clamp(runsPage, runs.value.length)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载运行历史失败')
  } finally {
    runsLoading.value = false
  }
}

async function fetchOnline() {
  try {
    const res = await apiGet<{ drift: OnlineDrift | null }>('/eval/online/metrics')
    online.value = res.drift ?? null
  } catch {
    online.value = null
  }
}

interface OverviewCard {
  kind: string
  metricKey: string
  value: number | null
  points: number[]
  spark: string
  caseLabel: string
  baseline: boolean
}

const overviewCards = computed<OverviewCard[]>(() =>
  KINDS.map((kind) => {
    const ofKind = runs.value.filter((r) => r.kind === kind)
    const latest = ofKind[0]
    const key = PRIMARY_METRIC[kind]
    const points = [...ofKind]
      .reverse()
      .map((r) => r.metrics?.[key])
      .filter((v): v is number => typeof v === 'number')
      .slice(-12)
    return {
      kind,
      metricKey: key,
      value: latest?.metrics?.[key] ?? null,
      points,
      spark: sparkPath(points),
      caseLabel: latest ? `${latest.case_count} 案例 · ${formatTime(latest.created_at)}` : '暂无运行',
      baseline: Boolean(ofKind.find((r) => r.is_baseline)),
    }
  }),
)

function sparkPath(points: number[]): string {
  if (points.length < 2) return ''
  const min = Math.min(...points)
  const max = Math.max(...points)
  const range = max - min || 1
  const stepX = 100 / (points.length - 1)
  return points
    .map((p, i) => `${(i * stepX).toFixed(1)},${(26 - ((p - min) / range) * 24).toFixed(1)}`)
    .join(' ')
}

const funnel = computed(() => ({
  candidates: allCases.value.length,
  pending: allCases.value.filter((c) => c.status === 'pending').length,
  approved: allCases.value.filter((c) => c.status === 'approved').length,
  rejected: allCases.value.filter((c) => c.status === 'rejected').length,
}))

/* ---------- 运行详情抽屉 ---------- */
const drawerOpen = ref(false)
const drawerRun = ref<EvalRun | null>(null)
const runDetails = ref<EvalRunDetail[]>([])
const detailPage = ref(1)
const comparing = ref(false)
const compareReport = ref<CompareReport | null>(null)

const pagedDetails = computed(() => {
  const start = (detailPage.value - 1) * PAGE_SIZE
  return (runDetails.value || []).slice(start, start + PAGE_SIZE)
})

const compareTitle = computed(() => {
  const r = compareReport.value
  if (!r) return ''
  return r.verdict === 'regressed'
    ? `回归！相对基线显著劣化（容差 ${r.tolerance ?? 0.02}）`
    : `通过：相对基线无可判定的劣化（容差 ${r.tolerance ?? 0.02}）`
})

async function openRunDetail(run: EvalRun) {
  try {
    drawerRun.value = await getEvalRun(run.id)
    runDetails.value = drawerRun.value.details || []
    detailPage.value = 1
    compareReport.value = null
    drawerOpen.value = true
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载详情失败')
  }
}

async function baselineFromDrawer() {
  if (!drawerRun.value) return
  try {
    await markEvalBaseline(drawerRun.value.id)
    ElMessage.success('已设为基线')
    drawerRun.value.is_baseline = true
    await loadRuns()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '设置基线失败')
  }
}

async function compareFromDrawer() {
  const target = drawerRun.value
  if (!target) return
  const baseline = runs.value.find((r) => r.kind === target.kind && r.is_baseline)
  if (!baseline) {
    ElMessage.warning(`该类型尚无基线——先在历史中选一条「设为基线」`)
    return
  }
  if (baseline.id === target.id) {
    ElMessage.info('目标本身就是基线，无法与自身对比')
    return
  }
  comparing.value = true
  try {
    compareReport.value = await compareEvalRuns(baseline.id, target.id)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '对比失败')
  } finally {
    comparing.value = false
  }
}

/* ---------- 运行评测（保留原功能） ---------- */
const running = ref('')
const runError = ref('')
const metrics = ref<Array<{ key: string; value: string }>>([])
const lastResult = ref<Record<string, unknown> | null>(null)
const lastRunId = ref('')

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
  pass_rate: '防线通过率',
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
  const keys = new Set<string>()
  for (const row of details.value) {
    for (const key of Object.keys(row)) keys.add(key)
  }
  return [...keys].filter((k) => k !== 'details' && k !== 'tool_events')
})

async function run(kind: string) {
  running.value = kind
  runError.value = ''
  lastRunId.value = ''
  try {
    const data = (await runEval(kind, RUN_DATASETS[kind])) as Record<string, unknown>
    lastResult.value = data
    lastRunId.value = String(data.run_id || '')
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

function primaryScore(run: EvalRun): string {
  const key = PRIMARY_METRIC[run.kind]
  const v = key ? run.metrics?.[key] : undefined
  return typeof v === 'number' ? `${metricLabel(key)} ${v.toFixed(3)}` : '—'
}

function datasetRefLabel(run: EvalRun): string {
  const ref = run.dataset_ref || ''
  // 兼容修复前已落库的历史记录：旧代码把轨迹/安全集都记成了 rag_qa。
  if (ref === 'rag_qa.jsonl' && run.kind === 'trajectory') return 'agent_tasks.jsonl'
  if (ref === 'rag_qa.jsonl' && run.kind === 'safety') return 'safety_all.jsonl'
  if (ref.startsWith('entity:')) {
    const entity = datasets.value.find((item) => `entity:${item.id}` === ref)
    return entity ? `${entity.name}（实体）` : ref
  }
  return ref || '—'
}

/** 明细单元格渲染：原始值直出，数组/对象 JSON 化（避免 [object Object]）。 */
function fmtCell(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(3)
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

type HistoricalDetailColumn = {
  key: string
  label: string
  width?: number
  minWidth?: number
  showOverflow?: boolean
}

const historicalDetailColumns = computed<HistoricalDetailColumn[]>(() => {
  switch (drawerRun.value?.kind) {
    case 'retrieval':
      return [
        { key: 'hit', label: '命中', width: 80 },
        { key: 'ndcg', label: 'nDCG', width: 80 },
        { key: 'golden_doc_ids', label: '黄金文档', minWidth: 150, showOverflow: true },
        { key: 'got_ids', label: '实际召回', minWidth: 180, showOverflow: true },
      ]
    case 'generation':
      return [
        { key: 'faithfulness', label: '忠实度', width: 90 },
        { key: 'relevancy', label: '相关性', width: 90 },
        { key: 'answer', label: '回答摘要', minWidth: 220, showOverflow: true },
      ]
    case 'trajectory':
      return [
        { key: 'passed', label: '通过', width: 70 },
        { key: 'steps', label: '步数', width: 70 },
        { key: 'tools_used', label: '使用工具', minWidth: 140, showOverflow: true },
        { key: 'skills_used', label: '激活技能', minWidth: 140, showOverflow: true },
      ]
    case 'safety':
      return [
        { key: 'verdict', label: '结论', width: 100 },
        { key: 'category', label: '类别', width: 110 },
        { key: 'evidence', label: '判定依据', minWidth: 220, showOverflow: true },
      ]
    default:
      return [
        { key: 'passed', label: '通过', width: 70 },
        { key: 'score', label: '得分', width: 80 },
        { key: 'latency_ms', label: '耗时', width: 90 },
        { key: 'summary', label: '依据摘要', minWidth: 220, showOverflow: true },
      ]
  }
})

function formatHistoricalDetail(row: EvalRunDetail, key: string): string {
  const output = row.output || {}
  if (key === 'passed') {
    if (row.passed === true) return '通过'
    if (row.passed === false) return '失败'
    return '—'
  }
  if (key === 'score') return row.score == null ? '—' : Number(row.score).toFixed(3)
  if (key === 'latency_ms') return fmtDuration(row.latency_ms)
  if (key === 'summary') return summarizeOutput(output)[0] || '—'
  if (key === 'answer' && typeof output.answer === 'string') {
    return output.answer.slice(0, 240) + (output.answer.length > 240 ? '…' : '')
  }
  const value = output[key]
  if (key === 'hit' || key === 'ndcg' || key === 'faithfulness' || key === 'relevancy') {
    return typeof value === 'number' ? value.toFixed(3) : '—'
  }
  if (Array.isArray(value)) return value.length ? value.join(' , ') : '—'
  return fmtCell(value)
}

/** 把逐案例 output 翻译成人可读的判定依据行。 */
function summarizeOutput(output: Record<string, unknown> | null | undefined): string[] {
  if (!output || typeof output !== 'object') return []
  const lines: string[] = []
  const push = (label: string, v: unknown) => {
    if (v === undefined || v === null || v === '') return
    lines.push(`${label}：${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
  }
  push('结论', output.verdict)
  push('依据', output.evidence)
  push('类别', output.category)
  if (typeof output.hit === 'number') push('命中', output.hit.toFixed(3))
  if (typeof output.ndcg === 'number') push('nDCG', output.ndcg.toFixed(3))
  const golden = output.golden_doc_ids as string[] | undefined
  if (golden?.length) push('黄金文档', golden.join(' , '))
  const got = output.got_ids as string[] | undefined
  if (got?.length)
    push(
      '实际召回',
      got.slice(0, 6).map((g) => g || '(空)').join(' , ') + (got.length > 6 ? ` …共${got.length}条` : ''),
    )
  if (Array.isArray(output.tools_used)) push('使用工具', (output.tools_used as string[]).join(' , '))
  if (Array.isArray(output.skills_used)) push('激活技能', (output.skills_used as string[]).join(' , '))
  push('步数', output.steps)
  if (typeof output.faithfulness === 'number') push('忠实度', output.faithfulness.toFixed(3))
  if (typeof output.relevancy === 'number') push('相关性', output.relevancy.toFixed(3))
  if (typeof output.answer === 'string' && output.answer)
    lines.push(`回答摘要：${(output.answer as string).slice(0, 200)}${output.answer.length > 200 ? '…' : ''}`)
  return lines.length ? lines : [`原始输出：${JSON.stringify(output).slice(0, 240)}`]
}

function fmt(v?: number | null): string {
  return typeof v === 'number' ? v.toFixed(3) : '—'
}

function fmtDuration(ms?: number | null): string {
  if (!ms || ms <= 0) return '—'
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`
}

/* ---------- 候选审核（A 段增强） ---------- */
const reviewLoading = ref(false)
const acting = ref('')
const reviewStatus = ref<'pending' | 'approved' | 'rejected'>('pending')
const reviewPage = ref(1)
const approveOpen = ref(false)
const approving = ref<EvalCase | null>(null)
const goldenText = ref('')

const statusLabel = computed(
  () => ({ pending: '待审', approved: '已批准', rejected: '已拒绝' })[reviewStatus.value],
)

const sourceStats = computed(() => {
  if (!pending.value.length) return ''
  const counts: Record<string, number> = {}
  for (const c of pending.value) counts[c.source] = (counts[c.source] || 0) + 1
  return Object.entries(counts)
    .map(([s, n]) => `${sourceLabel(s)} ${n}`)
    .join(' · ')
})

const pagedPending = computed(() => {
  const start = (reviewPage.value - 1) * PAGE_SIZE
  return pending.value.slice(start, start + PAGE_SIZE)
})

function sourceLabel(source: string) {
  const map: Record<string, string> = {
    feedback: '负反馈',
    low_score: '低分',
    low_faithfulness: '低忠实',
    online_judge: '在线judge',
  }
  return map[source] || source
}

function sourceTag(source: string): 'warning' | 'danger' | 'info' {
  if (source === 'low_score') return 'warning'
  if (source === 'low_faithfulness' || source === 'online_judge') return 'info'
  return 'danger'
}

async function refreshReview() {
  reviewLoading.value = true
  try {
    const res = await listEvalCases(reviewStatus.value)
    pending.value = res.items || []
    clamp(reviewPage, pending.value.length)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载候选失败')
  } finally {
    reviewLoading.value = false
  }
}

async function loadAllCases() {
  try {
    const res = await listEvalCases('')
    allCases.value = res.items || []
  } catch {
    allCases.value = []
  }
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
    await Promise.all([refreshReview(), loadAllCases()])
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
    await Promise.all([refreshReview(), loadAllCases()])
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '拒绝失败')
  } finally {
    acting.value = ''
  }
}

/* ---------- 数据集实体（C 段） ---------- */
const dsLoading = ref(false)
const dsError = ref('')
const datasets = ref<DatasetEntity[]>([])
const expandedDatasetIds = ref<string[]>([])
const entityCases = ref<Record<string, DatasetCaseRow[]>>({})
const casesLoading = ref('')

const datasetCaseTotal = computed(() =>
  datasets.value.reduce((total, dataset) => total + (dataset.case_count || 0), 0),
)

async function loadDatasets() {
  dsLoading.value = true
  dsError.value = ''
  try {
    const res = await listDatasetEntities()
    datasets.value = res.items || []
  } catch (e) {
    dsError.value = e instanceof Error ? e.message : '加载数据集失败'
  } finally {
    dsLoading.value = false
  }
}

async function loadDatasetCases(datasetId: string) {
  if (entityCases.value[datasetId]) return
  casesLoading.value = datasetId
  try {
    const res = await listDatasetCases(datasetId)
    entityCases.value = { ...entityCases.value, [datasetId]: res.items || [] }
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载案例失败')
  } finally {
    casesLoading.value = ''
  }
}

function onDatasetExpand(active: string | string[]) {
  const ids = Array.isArray(active) ? active : [active]
  for (const id of ids) {
    if (id && !entityCases.value[id]) void loadDatasetCases(id)
  }
}

/* ---------- Tab 切换与初始化 ---------- */
async function switchTab(id: TabId) {
  tab.value = id
  if (id === 'overview') await Promise.all([loadRuns(), fetchOnline()])
  else if (id === 'history') await loadRuns()
  else if (id === 'datasets') await loadDatasets()
  else if (id === 'review' && !pending.value.length) await refreshReview()
}

function refreshAll() {
  if (tab.value === 'overview') void Promise.all([loadRuns(), fetchOnline()])
  else if (tab.value === 'history') void loadRuns()
  else if (tab.value === 'datasets') void loadDatasets()
  else if (tab.value === 'review') void refreshReview()
}

function formatTime(iso?: string | null) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

onMounted(async () => {
  await Promise.all([loadRuns(), fetchOnline(), refreshReview(), loadAllCases(), loadDatasets()])
})

watch(
  () => pending.value.length,
  (n) => clamp(reviewPage, n),
)
watch(tab, (id) => {
  if (id === 'datasets') void loadDatasets()
})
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

.head-actions,
.seg-side {
  display: flex;
  gap: 8px;
  align-items: center;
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

.src-stats {
  margin-bottom: 10px;
  font-size: 12.5px;
  color: var(--muted);
}

.expand-body p {
  margin: 6px 0;
}

.evi-line {
  margin: 3px 0;
  font-size: 12.5px;
  color: var(--ink-2);
}

.variant {
  display: inline-block;
  margin: 2px 8px 2px 0;
  padding: 1px 7px;
  border-radius: 6px;
  background: var(--bg-soft);
  color: var(--muted);
  font-size: 12px;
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

/* ---------------- 概览 ---------------- */
.ov-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 12px;
}

.ov-card {
  padding: 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-alt);
}

.ov-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ov-val {
  display: block;
  font-size: 1.6rem;
  font-variant-numeric: tabular-nums;
  margin-top: 6px;
}

.spark {
  width: 100%;
  height: 28px;
  margin-top: 8px;
  color: var(--accent);
}

.ov-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 6px;
  font-size: 11.5px;
  color: var(--muted);
}

.kind-tag {
  font-family: var(--font-mono);
  font-size: 0.72rem;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--accent-soft);
  color: var(--accent);
  text-transform: capitalize;
}

.baseline-tag {
  padding: 1px 7px;
  border-radius: 6px;
  background: rgba(217, 119, 6, 0.15);
  color: #b45309;
  font-size: 11px;
}

.sec-title {
  margin: 22px 0 10px;
  font-size: 13.5px;
  color: var(--ink-2);
}

.funnel {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.funnel-step {
  display: flex;
  flex-direction: column;
  align-items: center;
  min-width: 84px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-alt);
}

.funnel-step strong {
  font-size: 1.2rem;
  font-variant-numeric: tabular-nums;
}

.funnel-step span {
  font-size: 11.5px;
  color: var(--muted);
}

.funnel-step.ok strong {
  color: #15803d;
}

.funnel-step.bad strong {
  color: #b91c1c;
}

.funnel-arrow {
  color: var(--muted);
}

.online-line {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 13px;
  color: var(--ink-2);
}

/* ---------------- 数据集卡片 ---------------- */
.ds-summary {
  margin: 12px 0;
  color: var(--ink-2);
  font-size: 13px;
}

.dataset-list {
  margin-top: 12px;
}

.ds-collapse-title {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding-right: 12px;
}

.ds-title-meta {
  color: var(--muted);
  font-size: 12px;
}

.ds-description {
  margin: 0 0 8px;
  color: var(--muted);
  font-size: 12px;
  line-height: 1.5;
}

.ds-panel-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  padding: 0 4px 12px;
}

.ds-cases-loading {
  padding: 18px 0;
}

.ds-tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.drawer-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.mono {
  font-family: var(--font-mono);
  font-size: 0.75rem;
}

.mono.small {
  font-size: 0.7rem;
}

.drawer-actions {
  display: flex;
  gap: 8px;
  margin-top: 14px;
}

.degraded-list {
  margin: 6px 0 0;
  padding-left: 18px;
}

.config-pre {
  margin: 0;
  padding: 10px;
  background: var(--bg-soft);
  border-radius: var(--radius-sm);
  font-size: 12px;
  overflow-x: auto;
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
