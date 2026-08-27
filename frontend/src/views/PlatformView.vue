<template>
  <div class="page platform-page">
    <header class="page-head" :class="{ 'agent-page-head': selectedAgent }">
      <div class="head-info">
        <button v-if="selectedAgent" type="button" class="back-link" @click="closeAgent">← 返回 Agent</button>
        <div v-else class="eyebrow">CONTROL PLANE</div>
        <h1>{{ selectedAgent ? selectedAgent.name : 'Agent' }}</h1>
        <p v-if="selectedAgent"><code class="mono">{{ selectedAgent.agent_id }}</code></p>
        <p v-else>创建、查找和管理租户内的 Agent</p>
      </div>
      <div class="head-actions">
        <span v-if="lastLoadedAt" class="last-loaded">更新于 {{ formatTime(lastLoadedAt) }}</span>
        <el-button v-if="!selectedAgent" type="primary" @click="openAgentDialog">创建 Agent</el-button>
        <el-tooltip
          v-else
          :disabled="canRunSelectedAgent"
          content="需要先完成门禁评测并激活一个 Release"
          placement="bottom"
        >
          <span><el-button type="primary" :disabled="!canRunSelectedAgent" @click="runSelectedAgent">运行 Agent</el-button></span>
        </el-tooltip>
        <el-button :loading="loading" @click="reload">刷新</el-button>
      </div>
    </header>

    <div class="page-body">
      <section v-if="!selectedAgent" class="overview" aria-label="Agent 概览">
        <div v-for="card in overview" :key="card.label" class="metric-card">
          <span class="metric-label">{{ card.label }}</span>
          <strong class="metric-value">{{ card.value }}</strong>
          <span class="metric-note">{{ card.note }}</span>
        </div>
      </section>

      <el-alert v-if="error" class="load-alert" :title="error" type="warning" show-icon :closable="false" />

      <section v-if="!selectedAgent" class="agent-directory">
        <div class="directory-toolbar">
          <div class="toolbar-title">
            <strong>Agent</strong>
            <span>{{ filteredAgents.length }} 个</span>
          </div>
          <el-input v-model="query" class="resource-search" clearable placeholder="搜索 Agent 名称或 ID" />
        </div>

        <div v-loading="loading" class="agent-grid">
          <article
            v-for="agent in filteredAgents"
            :key="agent.agent_id"
            class="agent-card"
            :class="{ 'is-runnable': hasActiveRelease(agent) }"
          >
            <button
              type="button"
              class="agent-card-run"
              :aria-label="hasActiveRelease(agent) ? `运行 ${agent.name}` : `${agent.name} 尚未发布`"
              @click="runAgent(agent)"
            >
              <div class="agent-card-head">
                <span class="agent-avatar" aria-hidden="true">{{ agentInitial(agent.name) }}</span>
                <span class="agent-identity">
                  <strong>{{ agent.name }}</strong>
                  <code>{{ agent.agent_id }}</code>
                </span>
                <span :class="['status-pill', hasActiveRelease(agent) ? 'status-ok' : 'status-warn']"><i />{{ hasActiveRelease(agent) ? '运行中' : '待发布' }}</span>
              </div>
              <div class="agent-card-stats">
                <span><small>当前版本</small><strong>{{ currentReleaseForAgent(agent)?.version || '未发布' }}</strong></span>
                <span><small>Release</small><strong>{{ releasesForAgent(agent.agent_id).length }}</strong></span>
                <span><small>运行次数</small><strong>{{ runsForAgent(agent.agent_id).length }}</strong></span>
              </div>
              <div class="agent-card-foot">
                <span>{{ hasActiveRelease(agent) ? '点击卡片开始运行' : '完成门禁并发布后可运行' }}</span>
              </div>
            </button>
            <button type="button" class="agent-card-config" @click="openAgent(agent)">配置 →</button>
          </article>
        </div>
        <el-empty v-if="!loading && !filteredAgents.length" description="暂无 Agent" :image-size="72" />
      </section>

      <template v-else>
        <section class="agent-summary" aria-label="Agent 状态">
          <div class="summary-item"><span>Release</span><strong>{{ selectedReleases.length }}</strong></div>
          <div class="summary-item"><span>当前版本</span><strong>{{ selectedCurrentRelease?.version || '未发布' }}</strong></div>
          <div class="summary-item"><span>运行次数</span><strong>{{ selectedRuns.length }}</strong></div>
          <div class="summary-item"><span>Action</span><strong>{{ selectedActions.length }}</strong></div>
        </section>

        <section class="resource-panel agent-detail-panel">
          <div class="resource-toolbar detail-toolbar">
            <div class="seg" role="tablist" aria-label="Agent 详情">
              <button
                v-for="item in detailTabs"
                :key="item.id"
                type="button"
                role="tab"
                class="seg-btn"
                :class="{ 'is-active': detailTab === item.id }"
                :aria-selected="detailTab === item.id"
                @click="detailTab = item.id"
              >
                {{ item.label }}
                <span v-if="item.id !== 'overview'" class="tab-count">{{ detailCount(item.id) }}</span>
              </button>
            </div>
            <el-input v-if="detailTab !== 'overview'" v-model="query" class="resource-search" clearable placeholder="搜索当前列表" />
          </div>

          <div v-if="detailTab === 'overview'" class="agent-overview">
            <section class="detail-section">
              <div class="detail-section-head">
                <div><h2>Agent 信息</h2><p>稳定身份与当前发布状态</p></div>
              </div>
              <dl class="definition-grid">
                <div><dt>显示名称</dt><dd>{{ selectedAgent.name }}</dd></div>
                <div><dt>Agent ID</dt><dd><code class="mono">{{ selectedAgent.agent_id }}</code></dd></div>
                <div><dt>创建时间</dt><dd>{{ formatTime(selectedAgent.created_at) }}</dd></div>
                <div><dt>当前 Release</dt><dd>{{ selectedCurrentRelease?.version || '未发布' }}</dd></div>
              </dl>
            </section>

            <section class="detail-section release-config">
              <div class="detail-section-head">
                <div><h2>Release 配置</h2><p>{{ selectedConfigRelease ? `${selectedConfigRelease.version} · ${statusLabel(selectedConfigRelease.status)}` : '尚未创建 Release' }}</p></div>
                <el-button v-if="selectedConfigRelease" size="small" @click="detailTab = 'releases'">查看 Release</el-button>
              </div>
              <template v-if="selectedConfigRelease">
                <dl class="definition-grid config-grid">
                  <div><dt>模型</dt><dd>{{ releaseSnapshot.model || '未配置' }}</dd></div>
                  <div><dt>最大步骤</dt><dd>{{ releaseBudget.max_steps ?? '—' }}</dd></div>
                  <div><dt>最长运行</dt><dd>{{ releaseBudget.max_duration_seconds ? `${releaseBudget.max_duration_seconds} 秒` : '—' }}</dd></div>
                  <div><dt>最大成本</dt><dd>{{ releaseBudget.max_cost_usd !== undefined ? `$${releaseBudget.max_cost_usd}` : '—' }}</dd></div>
                </dl>
                <div class="config-block">
                  <span class="config-label">能力白名单</span>
                  <div v-if="releaseCapabilities.length" class="tag-list"><el-tag v-for="item in releaseCapabilities" :key="item" size="small" effect="plain">{{ item }}</el-tag></div>
                  <span v-else class="muted-text">未开放能力</span>
                </div>
                <div class="config-block">
                  <span class="config-label">知识库范围</span>
                  <div v-if="releaseKnowledgeBases.length" class="tag-list"><el-tag v-for="item in releaseKnowledgeBases" :key="item" size="small" type="info" effect="plain">{{ knowledgeBaseLabel(item) }}</el-tag></div>
                  <span v-else class="muted-text">未绑定知识库</span>
                </div>
                <div class="config-block">
                  <span class="config-label">系统提示词</span>
                  <pre class="prompt-preview">{{ releaseSnapshot.system_prompt || '未配置系统提示词' }}</pre>
                </div>
              </template>
              <el-empty v-else description="暂无 Release 配置" :image-size="64" />
            </section>
          </div>

          <div v-else class="table-wrap">
          <el-table v-if="detailTab === 'releases'" v-loading="loading" :data="filteredSelectedReleases" empty-text="该 Agent 暂无 Release">
            <el-table-column prop="version" label="版本" width="120"><template #default="{ row }"><strong>{{ row.version }}</strong></template></el-table-column>
            <el-table-column label="状态" width="140"><template #default="{ row }"><span :class="['status-pill', `status-${releaseTone(row.status)}`]"><i />{{ statusLabel(row.status) }}</span></template></el-table-column>
            <el-table-column label="门禁" width="190">
              <template #default="{ row }">
                <span :class="['gate', `gate-${gateState(row)}`]">{{ gateLabel(row) }}</span>
                <el-button class="gate-detail-button" link size="small" @click="showGateDetails(row)">查看详情</el-button>
              </template>
            </el-table-column>
            <el-table-column label="模型" min-width="180"><template #default="{ row }">{{ row.snapshot?.model || '—' }}</template></el-table-column>
            <el-table-column label="创建时间" min-width="170"><template #default="{ row }"><span class="muted-text">{{ formatTime(row.created_at) }}</span></template></el-table-column>
            <el-table-column label="操作" width="170" fixed="right"><template #default="{ row }"><el-button v-if="row.status === 'draft'" size="small" @click="changeReleaseStatus(row.id, 'evaluating', 'Release 已进入评测')">进入评测</el-button><el-button v-else-if="row.status === 'evaluating' && gateState(row) === 'passed'" size="small" @click="changeReleaseStatus(row.id, 'staged', 'Release 已进入待发布')">确认待发布</el-button><el-button v-else-if="row.status === 'staged' && gateState(row) === 'passed'" size="small" type="primary" @click="activate(row.id)">激活</el-button><el-button v-else-if="row.status === 'active'" size="small" type="warning" @click="rollback(row.id)">回滚</el-button><span v-else class="muted-text">等待门禁结果</span></template></el-table-column>
          </el-table>

          <el-table v-else-if="detailTab === 'runs'" v-loading="loading" :data="filteredSelectedRuns" empty-text="该 Agent 暂无运行">
            <el-table-column prop="id" label="Run" min-width="240" show-overflow-tooltip><template #default="{ row }"><code class="mono">{{ row.id }}</code></template></el-table-column>
            <el-table-column prop="agent_release_id" label="Release" min-width="180" show-overflow-tooltip />
            <el-table-column prop="principal_id" label="执行人" min-width="150" show-overflow-tooltip />
            <el-table-column prop="trigger_source" label="来源" width="110" />
            <el-table-column label="状态" width="140"><template #default="{ row }"><span :class="['status-pill', `status-${runTone(row.status)}`]"><i />{{ statusLabel(row.status) }}</span></template></el-table-column>
            <el-table-column label="创建时间" min-width="170"><template #default="{ row }"><span class="muted-text">{{ formatTime(row.created_at) }}</span></template></el-table-column>
          </el-table>

          <el-table v-else v-loading="loading" :data="filteredSelectedActions" empty-text="该 Agent 暂无 Action">
            <el-table-column prop="id" label="Action" min-width="240" show-overflow-tooltip><template #default="{ row }"><code class="mono">{{ row.id }}</code></template></el-table-column>
            <el-table-column prop="run_id" label="Run" min-width="180" show-overflow-tooltip />
            <el-table-column prop="capability_id" label="能力" min-width="190" show-overflow-tooltip />
            <el-table-column label="状态" width="140"><template #default="{ row }"><span :class="['status-pill', `status-${actionTone(row.status)}`]"><i />{{ statusLabel(row.status) }}</span></template></el-table-column>
            <el-table-column prop="error_code" label="错误" min-width="180" show-overflow-tooltip><template #default="{ row }">{{ row.error_code || '—' }}</template></el-table-column>
          </el-table>
          </div>
        </section>
      </template>
    </div>

    <el-dialog
      v-model="agentDialogOpen"
      title="创建 Agent"
      width="720px"
      class="agent-onboarding-dialog"
      :close-on-click-modal="false"
      @closed="resetAgentForm"
    >
      <div class="dialog-intro">一次创建 Agent 定义和初始 Release。Release 会先保存为草稿，之后可在 Release 页完成门禁和发布。</div>
      <el-form class="onboarding-form" label-position="top" @submit.prevent="createAgent">
        <div class="form-section">
          <div class="form-section-title">Agent 信息</div>
          <div class="form-grid">
            <el-form-item label="Agent ID" required>
              <el-input v-model="agentForm.agent_id" placeholder="例如：support-agent" maxlength="128" />
              <div class="field-hint">租户内唯一，只作为稳定标识使用。</div>
            </el-form-item>
            <el-form-item label="显示名称" required>
              <el-input v-model="agentForm.name" placeholder="例如：客服助手" maxlength="256" />
            </el-form-item>
          </div>
        </div>

        <div class="form-section">
          <div class="form-section-title">初始 Release</div>
          <div class="form-grid">
            <el-form-item label="版本" required>
              <el-input v-model="agentForm.version" placeholder="例如：v1" maxlength="64" />
            </el-form-item>
            <el-form-item label="模型" required>
              <el-input v-model="agentForm.model" placeholder="例如：gpt-4o-mini" maxlength="256" />
            </el-form-item>
            <el-form-item label="能力白名单" class="form-item-wide">
              <el-select
                v-model="agentForm.capability_allowlist"
                multiple
                filterable
                collapse-tags
                collapse-tags-tooltip
                class="full-width"
                placeholder="选择允许使用的能力"
                no-data-text="暂无可用能力"
              >
                <el-option
                  v-for="option in capabilityOptions"
                  :key="option.value"
                  :label="option.label"
                  :value="option.value"
                  :disabled="option.disabled"
                />
              </el-select>
              <div class="field-hint">只允许 Release 使用这里选中的能力；未选择表示不开放额外能力。</div>
            </el-form-item>
            <el-form-item label="知识库范围" class="form-item-wide">
              <el-select
                v-model="agentForm.knowledge_base_ids"
                multiple
                filterable
                collapse-tags
                collapse-tags-tooltip
                class="full-width"
                placeholder="选择 Agent 可检索的知识库"
                :loading="loadingKnowledgeBases"
                no-data-text="暂无可用知识库"
              >
                <el-option v-for="kb in knowledgeBases" :key="kb.id" :label="kb.name" :value="kb.id" />
              </el-select>
              <div v-if="knowledgeBaseError" class="field-hint field-hint-error">{{ knowledgeBaseError }}</div>
              <div v-else class="field-hint">不选择则不绑定知识库范围。</div>
            </el-form-item>
            <el-form-item label="系统提示词" class="form-item-wide">
              <el-input v-model="agentForm.system_prompt" type="textarea" :rows="5" maxlength="12000" show-word-limit placeholder="定义 Agent 的职责、边界和回答风格" />
            </el-form-item>
          </div>
        </div>

        <div class="form-section">
          <div class="form-section-title">运行预算</div>
          <div class="form-grid budget-grid">
            <el-form-item label="最大步骤数" required>
              <el-input-number v-model="agentForm.max_steps" :min="1" :max="10000" controls-position="right" class="full-width" />
            </el-form-item>
            <el-form-item label="最大运行时长（秒）" required>
              <el-input-number v-model="agentForm.max_duration_seconds" :min="1" :max="86400" controls-position="right" class="full-width" />
            </el-form-item>
            <el-form-item label="最大成本（USD）" required>
              <el-input-number v-model="agentForm.max_cost_usd" :min="0" :max="100000" :precision="2" controls-position="right" class="full-width" />
            </el-form-item>
          </div>
        </div>

        <div v-if="formError" class="form-error">{{ formError }}</div>
      </el-form>
      <template #footer>
        <el-button @click="agentDialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="creatingAgent" @click="createAgent">创建 Agent 和 Release</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="gateDialogOpen" :title="`门禁详情${gateDetailRelease ? ` · ${gateDetailRelease.version}` : ''}`" width="680px">
      <div v-if="gateDetailRelease" class="gate-detail">
        <div class="gate-detail-head">
          <span :class="['status-pill', `gate-summary-${gateState(gateDetailRelease)}`]"><i />{{ gateLabel(gateDetailRelease) }}</span>
          <code class="mono">{{ gateDetailRelease.id }}</code>
        </div>
        <el-alert
          v-if="gateState(gateDetailRelease) === 'unassessed'"
          title="尚未执行门禁评测"
          description="当前 Release 没有门禁报告。进入评测后，由评测任务写入指标与通过结果；门禁通过并激活后才能运行 Agent。"
          type="info"
          show-icon
          :closable="false"
        />
        <template v-else>
          <dl class="gate-definition">
            <div><dt>评测状态</dt><dd>{{ gateStatus(gateDetailRelease) }}</dd></div>
            <div><dt>评测 Run</dt><dd>{{ gateRunId(gateDetailRelease) || '未记录' }}</dd></div>
            <div><dt>允许回退</dt><dd>{{ gateTolerance(gateDetailRelease) }}</dd></div>
          </dl>
          <section v-if="gateFailureReasons(gateDetailRelease).length" class="gate-detail-section">
            <h3>未通过原因</h3>
            <ul class="gate-reason-list"><li v-for="reason in gateFailureReasons(gateDetailRelease)" :key="reason">{{ reason }}</li></ul>
          </section>
          <section v-if="gateMetricRows(gateDetailRelease).length" class="gate-detail-section">
            <h3>评测指标</h3>
            <div class="gate-metrics">
              <div v-for="item in gateMetricRows(gateDetailRelease)" :key="item.name">
                <span>{{ item.name }}</span><strong>{{ item.value }}</strong><em v-if="item.delta">{{ item.delta }}</em>
              </div>
            </div>
          </section>
          <el-alert
            v-if="gateState(gateDetailRelease) === 'failed' && !gateFailureReasons(gateDetailRelease).length"
            title="门禁报告标记为未通过，但没有提供具体失败原因"
            description="请检查对应评测 Run 或重新执行评测，让报告写入 threshold_failures、degraded_metrics、reason 或 message。"
            type="warning"
            show-icon
            :closable="false"
          />
        </template>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  fetchPlatformActions,
  fetchPlatformAgents,
  fetchPlatformCapabilities,
  fetchPlatformReleases,
  fetchPlatformRuns,
  onboardPlatformAgent,
  transitionPlatformRelease,
  type PlatformAction,
  type PlatformAgent,
  type PlatformRelease,
  type PlatformRun,
} from '../api/platform'
import { listKnowledgeBases, type KnowledgeBaseItem } from '../api/documents'
import { resetConversation } from '../composables/useConversation'

type DetailTab = 'overview' | 'releases' | 'runs' | 'actions'
type GateState = 'passed' | 'failed' | 'unassessed'
const router = useRouter()
const detailTabs: { id: DetailTab; label: string }[] = [
  { id: 'overview', label: '概览' },
  { id: 'releases', label: 'Release' },
  { id: 'runs', label: 'Run' },
  { id: 'actions', label: 'Action' },
]
const selectedAgentId = ref('')
const detailTab = ref<DetailTab>('overview')
const loading = ref(false)
const error = ref('')
const query = ref('')
const lastLoadedAt = ref('')
const agentDialogOpen = ref(false)
const creatingAgent = ref(false)
const formError = ref('')
const gateDialogOpen = ref(false)
const gateDetailRelease = ref<PlatformRelease | null>(null)
const loadingKnowledgeBases = ref(false)
const knowledgeBaseError = ref('')
const knowledgeBases = ref<KnowledgeBaseItem[]>([])
const agentForm = ref({
  agent_id: '',
  name: '',
  version: 'v1',
  model: 'gpt-4o-mini',
  system_prompt: '',
  capability_allowlist: [] as string[],
  knowledge_base_ids: [] as string[],
  max_steps: 100,
  max_duration_seconds: 3600,
  max_cost_usd: 10,
})
const agents = ref<PlatformAgent[]>([])
const releases = ref<PlatformRelease[]>([])
const runs = ref<PlatformRun[]>([])
const actions = ref<PlatformAction[]>([])
const capabilities = ref<Record<string, unknown>[]>([])

const overview = computed(() => [
  { label: 'Agent', value: agents.value.length, note: '租户内已创建' },
  { label: '运行中', value: agents.value.filter((item) => item.current_release_id).length, note: '已有激活 Release' },
  { label: 'Release', value: releases.value.length, note: `${releases.value.filter((item) => item.status === 'draft').length} 个草稿` },
  { label: 'Run', value: runs.value.length, note: `${runs.value.filter((item) => ['queued', 'running'].includes(item.status)).length} 个进行中` },
])

const searchText = computed(() => query.value.trim().toLowerCase())
function matches(row: Record<string, unknown>) {
  if (!searchText.value) return true
  return Object.values(row).some((value) => String(value ?? '').toLowerCase().includes(searchText.value))
}
const filteredAgents = computed(() => agents.value.filter((row) => matches(row as unknown as Record<string, unknown>)))
const selectedAgent = computed(() => agents.value.find((item) => item.agent_id === selectedAgentId.value) || null)
const selectedReleases = computed(() => releasesForAgent(selectedAgentId.value))
const selectedReleaseIds = computed(() => new Set(selectedReleases.value.map((item) => item.id)))
const selectedRuns = computed(() => runs.value.filter((item) => selectedReleaseIds.value.has(item.agent_release_id)))
const selectedRunIds = computed(() => new Set(selectedRuns.value.map((item) => item.id)))
const selectedActions = computed(() => actions.value.filter((item) => item.run_id && selectedRunIds.value.has(item.run_id)))
const selectedCurrentRelease = computed(() => {
  const currentId = selectedAgent.value?.current_release_id
  return selectedReleases.value.find((item) => item.id === currentId)
    || selectedReleases.value.find((item) => item.status === 'active')
    || null
})
const selectedConfigRelease = computed(() => selectedCurrentRelease.value || selectedReleases.value[0] || null)
const canRunSelectedAgent = computed(() => Boolean(selectedAgent.value && selectedCurrentRelease.value?.status === 'active'))
const releaseSnapshot = computed<Record<string, unknown>>(() => selectedConfigRelease.value?.snapshot || {})
const releaseBudget = computed<Record<string, unknown>>(() => {
  const budget = releaseSnapshot.value.budget
  return budget && typeof budget === 'object' && !Array.isArray(budget) ? budget as Record<string, unknown> : {}
})
const releaseCapabilities = computed(() => stringList(releaseSnapshot.value.capability_allowlist))
const releaseKnowledgeBases = computed(() => stringList(releaseSnapshot.value.knowledge_base_ids))
const filteredSelectedReleases = computed(() => selectedReleases.value.filter((row) => matches(row as unknown as Record<string, unknown>)))
const filteredSelectedRuns = computed(() => selectedRuns.value.filter((row) => matches(row as unknown as Record<string, unknown>)))
const filteredSelectedActions = computed(() => selectedActions.value.filter((row) => matches(row as unknown as Record<string, unknown>)))
const capabilityOptions = computed(() => {
  const seen = new Set<string>()
  return capabilities.value
    .filter((row) => typeof row.capability_id === 'string' && !seen.has(row.capability_id))
    .map((row) => {
      const value = String(row.capability_id)
      seen.add(value)
      return {
        value,
        label: `${value}${row.version ? ` · v${row.version}` : ''}`,
        disabled: row.enabled === false,
      }
    })
})

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : []
}

function recordValue(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

function gateReport(release: PlatformRelease): Record<string, unknown> {
  const outer = recordValue(release.gate)
  const inner = recordValue(outer.gate)
  return {
    ...outer,
    ...inner,
    metrics: Object.keys(recordValue(inner.metrics)).length ? inner.metrics : outer.metrics,
    run_id: inner.run_id || outer.run_id,
  }
}

function gateState(release: PlatformRelease): GateState {
  const passed = gateReport(release).passed
  return passed === true ? 'passed' : passed === false ? 'failed' : 'unassessed'
}

function gateLabel(release: PlatformRelease) {
  return ({ passed: '通过', failed: '未通过', unassessed: '未评测' } as Record<GateState, string>)[gateState(release)]
}

function gateStatus(release: PlatformRelease) {
  const status = String(gateReport(release).status || '')
  return ({ passed: '通过', regressed: '指标回退', failed: '失败' } as Record<string, string>)[status] || status || gateLabel(release)
}

function gateRunId(release: PlatformRelease) {
  return String(gateReport(release).run_id || '')
}

function gateTolerance(release: PlatformRelease) {
  const tolerance = Number(gateReport(release).tolerance)
  return Number.isFinite(tolerance) ? `${(tolerance * 100).toFixed(1)}%` : '未记录'
}

function gateFailureReasons(release: PlatformRelease) {
  const report = gateReport(release)
  const reasons: string[] = []
  for (const key of ['reason', 'message']) {
    if (report[key]) reasons.push(String(report[key]))
  }
  const thresholdFailures = stringList(report.threshold_failures)
  const degradedMetrics = stringList(report.degraded_metrics)
  if (thresholdFailures.length) reasons.push(`未达到阈值：${thresholdFailures.join('、')}`)
  if (degradedMetrics.length) reasons.push(`相对基线回退：${degradedMetrics.join('、')}`)
  return [...new Set(reasons)]
}

function gateMetricRows(release: PlatformRelease) {
  const report = gateReport(release)
  const metrics = recordValue(report.metrics)
  const deltas = recordValue(report.deltas)
  return Object.entries(metrics).map(([name, rawValue]) => {
    const value = Number(rawValue)
    const delta = Number(deltas[name])
    return {
      name,
      value: Number.isFinite(value) ? value.toFixed(4).replace(/0+$/, '').replace(/\.$/, '') : String(rawValue),
      delta: Number.isFinite(delta) ? `${delta >= 0 ? '+' : ''}${delta.toFixed(4)}` : '',
    }
  })
}

function showGateDetails(release: PlatformRelease) {
  gateDetailRelease.value = release
  gateDialogOpen.value = true
}

function releasesForAgent(agentId: string) {
  return releases.value.filter((item) => item.agent_id === agentId)
}

function currentReleaseForAgent(agent: PlatformAgent) {
  const items = releasesForAgent(agent.agent_id)
  return items.find((item) => item.id === agent.current_release_id)
    || items.find((item) => item.status === 'active')
    || items[0]
    || null
}

function hasActiveRelease(agent: PlatformAgent) {
  return releasesForAgent(agent.agent_id).some((item) => item.status === 'active')
}

function runsForAgent(agentId: string) {
  const releaseIds = new Set(releasesForAgent(agentId).map((item) => item.id))
  return runs.value.filter((item) => releaseIds.has(item.agent_release_id))
}

function agentInitial(name: string) {
  return Array.from(name.trim())[0]?.toUpperCase() || 'A'
}

function detailCount(id: Exclude<DetailTab, 'overview'>) {
  return ({ releases: selectedReleases.value, runs: selectedRuns.value, actions: selectedActions.value })[id].length
}

function knowledgeBaseLabel(id: string) {
  return knowledgeBases.value.find((item) => item.id === id)?.name || id
}

function openAgent(agent: PlatformAgent) {
  selectedAgentId.value = agent.agent_id
  detailTab.value = 'overview'
  query.value = ''
  if (!knowledgeBases.value.length) void loadKnowledgeBases(false)
}

function closeAgent() {
  selectedAgentId.value = ''
  detailTab.value = 'overview'
  query.value = ''
}

function runSelectedAgent() {
  if (!selectedAgent.value) return
  runAgent(selectedAgent.value)
}

function runAgent(agent: PlatformAgent) {
  if (!hasActiveRelease(agent)) {
    ElMessage.warning('该 Agent 还没有 active Release，请先完成门禁并激活 Release')
    return
  }
  resetConversation()
  void router.push({ path: '/', query: { agent: agent.agent_id } })
}

function statusLabel(status: string) {
  return ({ active: '运行中', staged: '待发布', draft: '草稿', evaluating: '评测中', rolled_back: '已回滚', deprecated: '已废弃', queued: '排队中', running: '运行中', succeeded: '成功', failed: '失败', planned: '已计划', executing: '执行中', completed: '完成', blocked: '已阻断' } as Record<string, string>)[status] || status || '未知'
}
function releaseTone(status: string) { return status === 'active' ? 'ok' : ['failed', 'deprecated'].includes(status) ? 'danger' : 'warn' }
function runTone(status: string) { return ['succeeded', 'completed'].includes(status) ? 'ok' : ['failed', 'blocked'].includes(status) ? 'danger' : 'warn' }
function actionTone(status: string) { return ['succeeded', 'completed'].includes(status) ? 'ok' : ['failed', 'blocked'].includes(status) ? 'danger' : 'warn' }
function formatTime(value: string | null | undefined) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}

async function openAgentDialog() {
  formError.value = ''
  agentDialogOpen.value = true
  await loadKnowledgeBases(true)
}

async function loadKnowledgeBases(showError: boolean) {
  loadingKnowledgeBases.value = true
  if (showError) knowledgeBaseError.value = ''
  try {
    knowledgeBases.value = (await listKnowledgeBases()).items
  } catch (cause) {
    if (showError) knowledgeBaseError.value = cause instanceof Error ? `知识库加载失败：${cause.message}` : '知识库加载失败'
  } finally {
    loadingKnowledgeBases.value = false
  }
}

function resetAgentForm() {
  formError.value = ''
  knowledgeBaseError.value = ''
  agentForm.value = {
    agent_id: '',
    name: '',
    version: 'v1',
    model: 'gpt-4o-mini',
    system_prompt: '',
    capability_allowlist: [],
    knowledge_base_ids: [],
    max_steps: 100,
    max_duration_seconds: 3600,
    max_cost_usd: 10,
  }
}

async function createAgent() {
  formError.value = ''
  const agentId = agentForm.value.agent_id.trim()
  const name = agentForm.value.name.trim()
  const version = agentForm.value.version.trim()
  const model = agentForm.value.model.trim()
  if (!agentId || !name || !version || !model) {
    formError.value = 'Agent ID、显示名称、Release 版本和模型不能为空'
    return
  }
  creatingAgent.value = true
  try {
    const created = await onboardPlatformAgent({
      ...agentForm.value,
      agent_id: agentId,
      name,
      version,
      model,
      system_prompt: agentForm.value.system_prompt.trim(),
    })
    ElMessage.success('Agent 和初始 Release 已创建')
    agentDialogOpen.value = false
    await reload()
    selectedAgentId.value = created.agent.agent_id
    detailTab.value = 'releases'
    query.value = ''
  } catch (cause) {
    formError.value = cause instanceof Error ? cause.message : 'Agent 注册失败'
  } finally {
    creatingAgent.value = false
  }
}


async function reload() {
  loading.value = true
  error.value = ''
  const resources = [
    ['Agent', fetchPlatformAgents], ['Release', fetchPlatformReleases], ['Run', fetchPlatformRuns],
    ['Action', fetchPlatformActions], ['能力', fetchPlatformCapabilities],
  ] as const
  const results = await Promise.allSettled(resources.map(([, fetcher]) => fetcher()))
  const failed: string[] = []
  results.forEach((result, index) => {
    const name = resources[index][0]
    if (result.status === 'rejected') { failed.push(`${name}: ${result.reason instanceof Error ? result.reason.message : '加载失败'}`); return }
    const items = result.value.items
    if (index === 0) agents.value = items as PlatformAgent[]
    else if (index === 1) releases.value = items as PlatformRelease[]
    else if (index === 2) runs.value = items as PlatformRun[]
    else if (index === 3) actions.value = items as PlatformAction[]
    else if (index === 4) capabilities.value = items as Record<string, unknown>[]
  })
  error.value = failed.length ? `部分资源加载失败：${failed.join('；')}` : ''
  lastLoadedAt.value = new Date().toISOString()
  loading.value = false
}

async function activate(id: string) {
  try {
    await transitionPlatformRelease(id, 'active')
    ElMessage.success('Release 已激活')
    await reload()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '激活失败')
  }
}

async function changeReleaseStatus(id: string, status: string, successMessage: string) {
  try {
    await transitionPlatformRelease(id, status)
    ElMessage.success(successMessage)
    await reload()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : 'Release 状态更新失败')
  }
}

async function rollback(id: string) {
  try {
    await transitionPlatformRelease(id, 'rolled_back')
    ElMessage.success('Release 已回滚')
    await reload()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '回滚失败')
  }
}

onMounted(() => void reload())
</script>

<style scoped>
.platform-page { max-width: none; }
.page-head { flex-shrink: 0; display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 0 24px; min-height: 72px; border-bottom: 1px solid var(--border); }
.head-info h1 { margin: 0; font-size: 18px; font-weight: 600; line-height: 1.25; }
.head-info p { margin: 4px 0 0; color: var(--muted); font-size: 12px; }
.eyebrow { margin-bottom: 5px; color: var(--accent); font: 600 10px/1 var(--font-mono); letter-spacing: .08em; }
.back-link { margin: 0 0 5px; padding: 0; border: 0; color: var(--muted); background: transparent; cursor: pointer; font: 500 11px/1.2 var(--font); }
.back-link:hover { color: var(--ink); }
.head-actions { display: flex; align-items: center; gap: 12px; }
.last-loaded { color: var(--muted); font-size: 12px; }
.page-body { flex: 1; min-height: 0; overflow-y: auto; padding: 22px 24px 32px; }
.overview { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin-bottom: 20px; }
.metric-card { min-height: 104px; padding: 16px 18px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--bg-alt); }
.metric-label, .metric-note { display: block; color: var(--muted); font-size: 12px; }
.metric-value { display: block; margin: 8px 0 2px; font-size: 25px; line-height: 1; font-variant-numeric: tabular-nums; }
.load-alert { margin-bottom: 16px; }
.resource-panel { border: 1px solid var(--border); border-radius: var(--radius-sm); overflow: hidden; background: var(--bg); }
.resource-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 14px; padding: 10px 12px; border-bottom: 1px solid var(--border); background: var(--bg-alt); }
.directory-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 12px; }
.toolbar-title { display: flex; align-items: baseline; gap: 8px; }
.toolbar-title strong { font-size: 13px; }
.toolbar-title span { color: var(--muted); font-size: 11px; }
.seg { display: flex; gap: 3px; min-width: 0; overflow-x: auto; }
.seg-btn { appearance: none; border: 0; background: transparent; color: var(--muted); padding: 7px 10px; border-radius: 5px; white-space: nowrap; cursor: pointer; font: 500 12px/1.2 var(--font); }
.seg-btn:hover { color: var(--ink); background: var(--bg-soft); }
.seg-btn.is-active { color: var(--ink); background: var(--bg); box-shadow: 0 1px 3px rgba(0,0,0,.08); }
.tab-count { display: inline-block; min-width: 17px; margin-left: 4px; padding: 1px 4px; border-radius: 9px; color: var(--muted); background: var(--bg-soft); font-size: 10px; text-align: center; }
.is-active .tab-count { color: var(--accent); background: var(--accent-soft); }
.resource-search { width: 220px; flex: 0 0 220px; }
.table-wrap { overflow-x: auto; }
.table-wrap :deep(.el-table) { min-width: 760px; }
.table-wrap :deep(.el-table th.el-table__cell) { height: 42px; }
.table-wrap :deep(.el-table td.el-table__cell) { height: 54px; }
.agent-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; min-height: 120px; }
.agent-card { position: relative; min-width: 0; min-height: 184px; overflow: hidden; border: 1px solid var(--border); border-radius: 8px; color: var(--ink); background: var(--bg-alt); transition: border-color .16s ease, box-shadow .16s ease, transform .16s ease; }
.agent-card-run { display: block; width: 100%; min-height: 182px; padding: 0; border: 0; color: inherit; background: transparent; cursor: pointer; text-align: left; }
.agent-card:hover { border-color: color-mix(in srgb, var(--accent) 55%, var(--border)); box-shadow: 0 6px 18px rgba(0, 0, 0, .08); transform: translateY(-1px); }
.agent-card-run:focus-visible, .agent-card-config:focus-visible { outline: 2px solid var(--accent); outline-offset: -3px; }
.agent-card:not(.is-runnable) .agent-card-run { cursor: default; }
.agent-card:not(.is-runnable):hover { border-color: var(--border); box-shadow: none; transform: none; }
.agent-card-head { display: grid; grid-template-columns: 38px minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 16px; }
.agent-avatar { display: grid; width: 38px; height: 38px; place-items: center; border-radius: 7px; color: var(--accent); background: var(--accent-soft); font-size: 15px; font-weight: 700; }
.agent-identity { min-width: 0; }
.agent-identity strong, .agent-identity code { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.agent-identity strong { margin-bottom: 4px; font-size: 14px; }
.agent-identity code { color: var(--muted); font: 11px var(--font-mono); }
.agent-card-stats { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); background: var(--bg-soft); }
.agent-card-stats > span { min-width: 0; padding: 12px 14px; }
.agent-card-stats > span + span { border-left: 1px solid var(--border); }
.agent-card-stats small, .agent-card-stats strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.agent-card-stats small { margin-bottom: 5px; color: var(--muted); font-size: 10px; }
.agent-card-stats strong { font-size: 13px; font-weight: 600; }
.agent-card-foot { padding: 11px 88px 11px 16px; }
.agent-card-foot span { display: block; min-width: 0; overflow: hidden; color: var(--muted); font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.agent-card-config { position: absolute; right: 16px; bottom: 8px; padding: 3px 0; border: 0; color: var(--accent); background: transparent; cursor: pointer; font: 600 11px var(--font); }
.agent-card-config:hover { color: var(--ink); }
.mono { color: var(--ink-2); font: 12px var(--font-mono); }
.muted-text { color: var(--muted); }
.status-pill { display: inline-flex; align-items: center; gap: 6px; padding: 3px 8px; border-radius: 5px; font-size: 11px; white-space: nowrap; }
.status-pill i { width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
.status-ok { color: var(--ok); background: var(--ok-soft); }
.status-warn { color: var(--warn); background: var(--warn-soft); }
.status-danger { color: var(--danger); background: var(--danger-soft); }
.gate { display: inline-block; min-width: 44px; font-size: 12px; }
.gate-passed { color: var(--ok); }
.gate-failed { color: var(--danger); }
.gate-unassessed { color: var(--muted); }
.gate-detail-button { margin-left: 8px; }
.gate-detail-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 18px; }
.gate-summary-passed { color: var(--ok); background: var(--ok-soft); }
.gate-summary-failed { color: var(--danger); background: var(--danger-soft); }
.gate-summary-unassessed { color: var(--muted); background: var(--bg-soft); }
.gate-definition { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin: 0; padding: 14px 0 18px; border-bottom: 1px solid var(--border); }
.gate-definition div { min-width: 0; }
.gate-definition dt { margin-bottom: 5px; color: var(--muted); font-size: 11px; }
.gate-definition dd { margin: 0; overflow: hidden; font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.gate-detail-section { padding: 18px 0; }
.gate-detail-section + .gate-detail-section { border-top: 1px solid var(--border); }
.gate-detail-section h3 { margin: 0 0 10px; font-size: 12px; }
.gate-reason-list { margin: 0; padding-left: 18px; color: var(--danger); font-size: 12px; line-height: 1.7; }
.gate-metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); border: 1px solid var(--border); border-radius: 5px; overflow: hidden; }
.gate-metrics > div { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: 8px; min-width: 0; padding: 9px 11px; }
.gate-metrics > div:nth-child(even) { border-left: 1px solid var(--border); }
.gate-metrics > div:nth-child(n + 3) { border-top: 1px solid var(--border); }
.gate-metrics span { overflow: hidden; color: var(--muted); font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.gate-metrics strong { font: 600 12px var(--font-mono); }
.gate-metrics em { color: var(--muted); font: normal 10px var(--font-mono); }
.agent-summary { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); margin-bottom: 16px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--bg-alt); }
.summary-item { min-width: 0; padding: 14px 18px; }
.summary-item + .summary-item { border-left: 1px solid var(--border); }
.summary-item span { display: block; margin-bottom: 5px; color: var(--muted); font-size: 11px; }
.summary-item strong { display: block; overflow: hidden; font-size: 17px; text-overflow: ellipsis; white-space: nowrap; }
.detail-toolbar { min-height: 49px; }
.agent-overview { background: var(--bg); }
.detail-section { padding: 20px; }
.detail-section + .detail-section { border-top: 1px solid var(--border); }
.detail-section-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 18px; }
.detail-section-head h2 { margin: 0; font-size: 14px; font-weight: 600; }
.detail-section-head p { margin: 4px 0 0; color: var(--muted); font-size: 11px; }
.definition-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 18px; margin: 0; }
.definition-grid div { min-width: 0; }
.definition-grid dt, .config-label { display: block; margin-bottom: 6px; color: var(--muted); font-size: 11px; }
.definition-grid dd { min-width: 0; margin: 0; overflow: hidden; color: var(--ink); font-size: 13px; text-overflow: ellipsis; white-space: nowrap; }
.config-grid { margin-bottom: 20px; }
.config-block + .config-block { margin-top: 17px; }
.tag-list { display: flex; flex-wrap: wrap; gap: 6px; }
.prompt-preview { max-height: 180px; margin: 0; overflow: auto; padding: 12px; border: 1px solid var(--border); border-radius: 5px; color: var(--ink-2); background: var(--bg-soft); font: 12px/1.65 var(--font-mono); white-space: pre-wrap; overflow-wrap: anywhere; }
.dialog-intro { margin: -4px 0 18px; color: var(--muted); font-size: 12px; line-height: 1.6; }
.field-hint { margin-top: 5px; color: var(--muted); font-size: 11px; line-height: 1.45; }
.form-error { margin-top: -4px; color: var(--danger); font-size: 12px; }
.onboarding-form { max-height: min(630px, calc(100vh - 300px)); overflow-y: auto; padding: 0 3px 2px 1px; }
.form-section + .form-section { margin-top: 18px; padding-top: 17px; border-top: 1px solid var(--border); }
.form-section-title { margin-bottom: 12px; color: var(--ink); font-size: 12px; font-weight: 600; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.form-item-wide { grid-column: 1 / -1; }
.full-width { width: 100%; }
.budget-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.field-hint-error { color: var(--danger); }
:deep(.agent-onboarding-dialog) { max-width: calc(100vw - 24px); }
@media (max-width: 900px) {
  .overview { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .definition-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 720px) {
  .page-head { padding: 14px; min-height: 74px; }
  .page-head.agent-page-head { padding-top: 34px; min-height: 104px; align-items: flex-start; }
  .agent-page-head .head-actions { padding-top: 5px; }
  .head-actions { gap: 7px; }
  .last-loaded { display: none; }
  .page-body { padding: 14px; }
  .resource-toolbar { align-items: stretch; flex-direction: column; }
  .directory-toolbar { align-items: stretch; flex-direction: column; }
  .detail-toolbar { min-height: 0; }
  .resource-search { width: 100%; flex-basis: auto; }
  .agent-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .summary-item:nth-child(3) { border-left: 0; border-top: 1px solid var(--border); }
  .summary-item:nth-child(4) { border-top: 1px solid var(--border); }
  .detail-section { padding: 16px; }
  .agent-grid { grid-template-columns: 1fr; }
  .form-grid, .budget-grid { grid-template-columns: 1fr; }
  .form-item-wide { grid-column: auto; }
  :deep(.agent-onboarding-dialog) { width: calc(100% - 24px) !important; margin-top: 6vh; }
  .gate-definition { grid-template-columns: 1fr; }
  .gate-metrics { grid-template-columns: 1fr; }
  .gate-metrics > div:nth-child(even) { border-left: 0; }
  .gate-metrics > div:nth-child(n + 2) { border-top: 1px solid var(--border); }
}
@media (max-width: 420px) {
  .overview { gap: 8px; }
  .metric-card { padding: 13px; min-height: 94px; }
  .metric-value { font-size: 22px; }
  .definition-grid { grid-template-columns: 1fr; gap: 14px; }
  .head-actions .el-button { padding-inline: 10px; }
}
</style>
