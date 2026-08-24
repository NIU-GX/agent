<template>
  <div class="page">
    <header class="page-head">
      <div class="head-info">
        <h1>用量</h1>
        <p>网关侧模型调用与 Token 汇总</p>
      </div>
      <el-button :loading="loading" @click="refresh">刷新</el-button>
    </header>

    <div class="page-body">
      <el-alert
        v-if="error"
        :title="error"
        type="error"
        show-icon
        :closable="false"
        class="load-error"
      />

      <div class="cards">
        <div class="stat-card">
          <span class="card-key">调用次数</span>
          <strong class="card-val">{{ summary?.calls ?? '—' }}</strong>
        </div>
        <div class="stat-card">
          <span class="card-key">总 Token</span>
          <strong class="card-val">{{ formatNumber(summary?.total_tokens) }}</strong>
        </div>
        <div class="stat-card">
          <span class="card-key">累计成本 (USD)</span>
          <strong class="card-val">{{ formatCost(summary?.cost_usd) }}</strong>
        </div>
      </div>

      <el-table v-loading="loading" :data="pagedRecent">
        <el-table-column label="模型" min-width="200">
          <template #default="{ row }">
            <code class="model">{{ row.model }}</code>
          </template>
        </el-table-column>
        <el-table-column label="Prompt Tokens" width="140" align="right">
          <template #default="{ row }">
            <span class="num">{{ row.prompt_tokens }}</span>
          </template>
        </el-table-column>
        <el-table-column label="Completion Tokens" width="160" align="right">
          <template #default="{ row }">
            <span class="num">{{ row.completion_tokens }}</span>
          </template>
        </el-table-column>
        <el-table-column label="总 Token" width="120" align="right">
          <template #default="{ row }">
            <span class="num strong">{{ row.total_tokens }}</span>
          </template>
        </el-table-column>
        <el-table-column label="成本 (USD)" width="120" align="right">
          <template #default="{ row }">
            <span class="num">{{ row.cost_usd.toFixed(6) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="时间" width="160">
          <template #default="{ row }">
            <span class="time">{{ formatTime(row.created_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="Request ID" min-width="180">
          <template #default="{ row }">
            <code class="rid">{{ row.request_id || '—' }}</code>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty">暂无调用记录</div>
        </template>
      </el-table>
    </div>

    <footer v-if="recent.length" class="page-foot">
      <el-pagination
        v-model:current-page="page"
        :page-size="PAGE_SIZE"
        :total="recent.length"
        layout="total, prev, pager, next"
        background
      />
    </footer>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { fetchUsage, type UsageRecordItem, type UsageSummary } from '../api/usage'

const PAGE_SIZE = 10
/** 后端单次返回上限 200，够 20 页 */
const FETCH_LIMIT = 200

const loading = ref(false)
const error = ref('')
const summary = ref<UsageSummary | null>(null)
const recent = ref<UsageRecordItem[]>([])
const page = ref(1)

const pagedRecent = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return recent.value.slice(start, start + PAGE_SIZE)
})

watch(() => recent.value.length, (n) => {
  page.value = Math.min(page.value, Math.max(1, Math.ceil(n / PAGE_SIZE)))
})

function formatNumber(v?: number) {
  if (v == null) return '—'
  return v.toLocaleString()
}

function formatCost(v?: number) {
  if (v == null) return '—'
  return `$${v.toFixed(4)}`
}

function formatTime(iso?: string | null) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    const data = await fetchUsage(FETCH_LIMIT)
    summary.value = data.summary || null
    recent.value = data.recent || []
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载用量失败'
  } finally {
    loading.value = false
  }
}

onMounted(refresh)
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

.page-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 24px;
}

.load-error {
  margin-bottom: 14px;
}

/* ---------------- 统计卡 ---------------- */
.cards {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}

.stat-card {
  flex: 1;
  min-width: 180px;
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg-alt);
}

.card-key {
  display: block;
  font-size: 0.75rem;
  color: var(--muted);
  margin-bottom: 6px;
}

.card-val {
  font-size: 1.5rem;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}

/* ---------------- 表格 ---------------- */
.model {
  font-family: var(--font-mono);
  font-size: 0.82rem;
}

.num {
  font-variant-numeric: tabular-nums;
  font-family: var(--font-mono);
}

.num.strong {
  font-weight: 600;
}

.time {
  color: var(--muted);
  font-size: 12px;
}

.rid {
  font-family: var(--font-mono);
  font-size: 0.72rem;
  color: var(--muted);
}

.empty {
  padding: 64px 24px;
  text-align: center;
  color: var(--muted);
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
  .page-foot {
    padding-left: 14px;
    padding-right: 14px;
  }

  .page-body {
    padding: 12px 14px;
  }
}
</style>
