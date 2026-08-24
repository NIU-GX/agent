<template>
  <div class="page">
    <header class="page-head">
      <div class="head-info">
        <h1>能力</h1>
        <p>Tool / Skill / MCP 动态注册与管理；写操作立即热注入运行时。</p>
      </div>
      <div class="head-actions">
        <el-button @click="reload">刷新</el-button>
        <el-button v-if="tab === 'tools'" type="primary" @click="openCreateTool">新建 Webhook</el-button>
        <el-button v-else-if="tab === 'skills'" type="primary" @click="openCreateSkill">新建 Skill</el-button>
        <el-button v-else type="primary" @click="openCreateMcp">新建 MCP</el-button>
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
          @click="tab = t.id"
        >
          {{ t.label }}
        </button>
      </div>
      <el-input
        v-model="activeQuery"
        class="seg-search"
        placeholder="搜索…"
        clearable
        :prefix-icon="undefined"
      />
    </div>

    <!-- Tools -->
    <div v-show="tab === 'tools'" class="page-body">
      <el-table v-loading="loading" :data="pagedTools" empty-text="暂无工具" @row-click="(row: AdminTool) => selectTool(row.name)">
        <el-table-column prop="name" label="名称" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="mono-name">{{ row.name }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="描述" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">{{ row.description || '—' }}</template>
        </el-table-column>
        <el-table-column prop="source" label="来源" width="120" />
        <el-table-column prop="tier" label="层级" width="90" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <span :class="row.enabled ? 'on' : 'off'">{{ row.enabled ? '启用' : '禁用' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- Skills -->
    <div v-show="tab === 'skills'" class="page-body">
      <el-table v-loading="loading" :data="pagedSkills" empty-text="暂无 Skills" @row-click="(row: AdminSkill) => selectSkill(row.name)">
        <el-table-column prop="name" label="名称" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="mono-name">{{ row.name }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="description" label="描述" min-width="260" show-overflow-tooltip>
          <template #default="{ row }">{{ row.description || '—' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <span :class="row.enabled ? 'on' : 'off'">{{ row.enabled ? '启用' : '禁用' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- MCP -->
    <div v-show="tab === 'mcp'" class="page-body">
      <el-table v-loading="loading" :data="pagedMcp" empty-text="未配置 MCP Server" @row-click="(row: AdminMcpServer) => selectMcp(row.name)">
        <el-table-column prop="name" label="名称" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="mono-name">{{ row.name }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="command" label="命令" min-width="200" show-overflow-tooltip />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <span :class="row.enabled ? 'on' : 'off'">{{ row.enabled ? '启用' : '禁用' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="错误" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.last_error" class="err">{{ row.last_error }}</span>
            <span v-else class="dim">—</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <footer class="page-foot">
      <el-pagination
        v-model:current-page="activePage"
        :page-size="PAGE_SIZE"
        :total="activeTotal"
        layout="total, prev, pager, next"
        background
      />
    </footer>

    <!-- Tool 编辑抽屉 -->
    <el-drawer v-model="toolOpen" size="560px" :title="toolDetail ? toolDetail.name : '工具'">
      <template v-if="toolDetail">
        <div class="detail-head">
          <code class="key">{{ toolDetail.source }} · {{ toolDetail.tier }}</code>
          <el-switch
            :model-value="toolDetail.enabled"
            :loading="toggling"
            @change="(v: boolean) => toggleTool(toolDetail!.name, v)"
          />
        </div>
        <template v-if="toolDetail.mutable">
          <label class="field-label">描述</label>
          <el-input v-model="toolForm.description" />
          <label class="field-label">Webhook URL</label>
          <el-input v-model="toolForm.webhook_url" />
          <label class="field-label">Method</label>
          <el-input v-model="toolForm.webhook_method" />
          <label class="field-label">Timeout (sec)</label>
          <el-input-number v-model="toolForm.timeout_sec" :min="1" :max="600" class="num-input" />
          <label class="field-label">Parameters (JSON)</label>
          <el-input v-model="toolForm.parametersJson" type="textarea" :rows="6" spellcheck="false" class="mono" />
          <label class="field-label">Headers (JSON)</label>
          <el-input v-model="toolForm.headersJson" type="textarea" :rows="3" spellcheck="false" class="mono" />
          <div class="publish-row">
            <el-button type="primary" :loading="saving" @click="saveTool">保存</el-button>
            <el-button type="danger" plain :loading="deleting" @click="removeTool">删除</el-button>
          </div>
        </template>
        <template v-else>
          <p class="d-desc">内置 / 元工具只读；可通过开关启用或禁用。</p>
          <pre class="code-block">{{ JSON.stringify(toolDetail.parameters || {}, null, 2) }}</pre>
        </template>
      </template>
    </el-drawer>

    <!-- Skill 编辑抽屉 -->
    <el-drawer v-model="skillOpen" size="560px" :title="skillDetail ? skillDetail.name : 'Skill'">
      <template v-if="skillDetail">
        <div class="detail-head">
          <span />
          <el-switch
            :model-value="skillDetail.enabled"
            :loading="toggling"
            @change="(v: boolean) => toggleSkill(skillDetail!.name, v)"
          />
        </div>
        <label class="field-label">描述</label>
        <el-input v-model="skillForm.description" />
        <label class="field-label">绑定 tools（逗号分隔）</label>
        <el-input v-model="skillForm.toolsText" />
        <label class="field-label">绑定 mcp（逗号分隔）</label>
        <el-input v-model="skillForm.mcpText" />
        <label class="field-label">正文</label>
        <el-input v-model="skillForm.body" type="textarea" :rows="12" spellcheck="false" class="mono" />
        <div class="publish-row">
          <el-button type="primary" :loading="saving" @click="saveSkill">保存</el-button>
          <el-button type="danger" plain :loading="deleting" @click="removeSkill">删除</el-button>
        </div>
      </template>
    </el-drawer>

    <!-- MCP 编辑抽屉 -->
    <el-drawer v-model="mcpOpen" size="560px" :title="mcpDetail ? mcpDetail.name : 'MCP Server'">
      <template v-if="mcpDetail">
        <div class="detail-head">
          <span />
          <el-switch
            :model-value="mcpDetail.enabled"
            :loading="toggling"
            @change="(v: boolean) => toggleMcp(mcpDetail!.name, v)"
          />
        </div>
        <label class="field-label">Command</label>
        <el-input v-model="mcpForm.command" />
        <label class="field-label">Args (JSON 数组)</label>
        <el-input v-model="mcpForm.argsJson" type="textarea" :rows="3" spellcheck="false" class="mono" />
        <label class="field-label">Env (JSON 对象)</label>
        <el-input v-model="mcpForm.envJson" type="textarea" :rows="3" spellcheck="false" class="mono" />
        <p v-if="mcpDetail.last_error" class="err">{{ mcpDetail.last_error }}</p>
        <div v-if="mcpDetail.tools?.length" class="binds">
          已发现：{{ mcpDetail.tools.map((t) => t.name).join(' · ') }}
        </div>
        <div class="publish-row">
          <el-button type="primary" :loading="saving" @click="saveMcp">保存</el-button>
          <el-button :loading="reconnecting" @click="doReconnect">重连</el-button>
          <el-button type="danger" plain :loading="deleting" @click="removeMcp">删除</el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 创建对话框 -->
    <el-dialog v-model="createToolOpen" title="新建 Webhook 工具" width="520px">
      <label class="field-label">名称</label>
      <el-input v-model="newTool.name" />
      <label class="field-label">描述</label>
      <el-input v-model="newTool.description" />
      <label class="field-label">Webhook URL</label>
      <el-input v-model="newTool.webhook_url" />
      <label class="field-label">Parameters JSON</label>
      <el-input v-model="newTool.parametersJson" type="textarea" :rows="4" spellcheck="false" class="mono" />
      <template #footer>
        <el-button @click="createToolOpen = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="createTool">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="createSkillOpen" title="新建 Skill" width="520px">
      <label class="field-label">名称</label>
      <el-input v-model="newSkill.name" />
      <label class="field-label">描述</label>
      <el-input v-model="newSkill.description" />
      <label class="field-label">正文</label>
      <el-input v-model="newSkill.body" type="textarea" :rows="8" spellcheck="false" class="mono" />
      <template #footer>
        <el-button @click="createSkillOpen = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="createSkillItem">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="createMcpOpen" title="新建 MCP Server" width="520px">
      <label class="field-label">名称</label>
      <el-input v-model="newMcp.name" />
      <label class="field-label">Command</label>
      <el-input v-model="newMcp.command" />
      <label class="field-label">Args (JSON)</label>
      <el-input v-model="newMcp.argsJson" type="textarea" :rows="3" spellcheck="false" class="mono" />
      <template #footer>
        <el-button @click="createMcpOpen = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="createMcpItem">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, reactive, ref } from 'vue'
import {
  createMcpServer,
  deleteMcpServer,
  listAdminMcp,
  reconnectMcp,
  setMcpEnabled,
  updateMcpServer,
  type AdminMcpServer,
} from '../api/mcp'
import {
  createSkill,
  deleteSkill,
  getAdminSkill,
  listAdminSkills,
  setSkillEnabled,
  updateSkill,
  type AdminSkill,
} from '../api/skills'
import {
  createWebhookTool,
  deleteWebhookTool,
  listAdminTools,
  setToolEnabled,
  updateWebhookTool,
  type AdminTool,
} from '../api/tools'

const PAGE_SIZE = 10

const tabs = [
  { id: 'tools', label: 'Tools' },
  { id: 'skills', label: 'Skills' },
  { id: 'mcp', label: 'MCP' },
] as const

const tab = ref<(typeof tabs)[number]['id']>('tools')
const loading = ref(false)
const saving = ref(false)
const deleting = ref(false)
const toggling = ref(false)
const reconnecting = ref(false)

const tools = ref<AdminTool[]>([])
const skills = ref<AdminSkill[]>([])
const mcp = ref<AdminMcpServer[]>([])

const toolQuery = ref('')
const skillQuery = ref('')
const mcpQuery = ref('')
const toolPage = ref(1)
const skillPage = ref(1)
const mcpPage = ref(1)

const toolOpen = ref(false)
const skillOpen = ref(false)
const mcpOpen = ref(false)

const activeQuery = computed({
  get: () => (tab.value === 'tools' ? toolQuery.value : tab.value === 'skills' ? skillQuery.value : mcpQuery.value),
  set: (v: string) => {
    if (tab.value === 'tools') toolQuery.value = v
    else if (tab.value === 'skills') skillQuery.value = v
    else mcpQuery.value = v
  },
})

const activePage = computed({
  get: () => (tab.value === 'tools' ? toolPage.value : tab.value === 'skills' ? skillPage.value : mcpPage.value),
  set: (v: number) => {
    if (tab.value === 'tools') toolPage.value = v
    else if (tab.value === 'skills') skillPage.value = v
    else mcpPage.value = v
  },
})

function match(query: string, ...fields: Array<string | undefined | null>) {
  const q = query.trim().toLowerCase()
  if (!q) return true
  return fields.some((f) => (f || '').toLowerCase().includes(q))
}

const filteredTools = computed(() =>
  tools.value.filter((t) => match(toolQuery.value, t.name, t.description)),
)
const filteredSkills = computed(() =>
  skills.value.filter((s) => match(skillQuery.value, s.name, s.description)),
)
const filteredMcp = computed(() =>
  mcp.value.filter((m) => match(mcpQuery.value, m.name, m.command)),
)

function paginate<T>(items: T[], page: number): T[] {
  const start = (page - 1) * PAGE_SIZE
  return items.slice(start, start + PAGE_SIZE)
}

const pagedTools = computed(() => paginate(filteredTools.value, toolPage.value))
const pagedSkills = computed(() => paginate(filteredSkills.value, skillPage.value))
const pagedMcp = computed(() => paginate(filteredMcp.value, mcpPage.value))

const activeTotal = computed(() =>
  tab.value === 'tools'
    ? filteredTools.value.length
    : tab.value === 'skills'
      ? filteredSkills.value.length
      : filteredMcp.value.length,
)

const selectedTool = ref('')
const selectedSkill = ref('')
const selectedMcp = ref('')
const toolDetail = ref<AdminTool | null>(null)
const skillDetail = ref<AdminSkill | null>(null)
const mcpDetail = ref<AdminMcpServer | null>(null)

const toolForm = reactive({
  description: '',
  webhook_url: '',
  webhook_method: 'POST',
  timeout_sec: 30,
  parametersJson: '{}',
  headersJson: '{}',
})
const skillForm = reactive({
  description: '',
  body: '',
  toolsText: '',
  mcpText: '',
})
const mcpForm = reactive({
  command: '',
  argsJson: '[]',
  envJson: '{}',
})

const createToolOpen = ref(false)
const createSkillOpen = ref(false)
const createMcpOpen = ref(false)
const newTool = reactive({
  name: '',
  description: '',
  webhook_url: '',
  parametersJson: '{"type":"object","properties":{}}',
})
const newSkill = reactive({ name: '', description: '', body: '' })
const newMcp = reactive({ name: '', command: '', argsJson: '[]' })

function parseJson<T>(text: string, fallback: T): T {
  try {
    return JSON.parse(text) as T
  } catch {
    throw new Error('JSON 格式无效')
  }
}

function splitCsv(text: string): string[] {
  return text
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}

async function reload() {
  loading.value = true
  try {
    const [t, s, m] = await Promise.allSettled([
      listAdminTools(),
      listAdminSkills(),
      listAdminMcp(),
    ])
    if (t.status === 'fulfilled') tools.value = t.value.items || []
    if (s.status === 'fulfilled') skills.value = s.value.items || []
    if (m.status === 'fulfilled') mcp.value = m.value.items || []
    if (selectedTool.value) await refreshToolDetail(selectedTool.value)
    if (selectedSkill.value) await refreshSkillDetail(selectedSkill.value)
    if (selectedMcp.value) refreshMcpDetail(selectedMcp.value)
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
}

async function refreshToolDetail(name: string) {
  const item = tools.value.find((x) => x.name === name) || null
  toolDetail.value = item
  if (!item) return
  toolForm.description = item.description || ''
  toolForm.webhook_url = item.webhook_url || ''
  toolForm.webhook_method = item.webhook_method || 'POST'
  toolForm.timeout_sec = item.timeout_sec || 30
  toolForm.parametersJson = JSON.stringify(item.parameters || {}, null, 2)
  toolForm.headersJson = JSON.stringify(item.webhook_headers || {}, null, 2)
}

async function selectTool(name: string) {
  selectedTool.value = name
  await refreshToolDetail(name)
  toolOpen.value = true
}

async function refreshSkillDetail(name: string) {
  try {
    const item = await getAdminSkill(name)
    skillDetail.value = item
    skillForm.description = item.description || ''
    skillForm.body = item.body || ''
    skillForm.toolsText = (item.tools || []).join(', ')
    skillForm.mcpText = (item.mcp || []).join(', ')
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '加载 Skill 失败')
  }
}

async function selectSkill(name: string) {
  selectedSkill.value = name
  await refreshSkillDetail(name)
  skillOpen.value = true
}

function refreshMcpDetail(name: string) {
  const item = mcp.value.find((x) => x.name === name) || null
  mcpDetail.value = item
  if (!item) return
  mcpForm.command = item.command || ''
  mcpForm.argsJson = JSON.stringify(item.args || [], null, 2)
  mcpForm.envJson = JSON.stringify(item.env || {}, null, 2)
}

function selectMcp(name: string) {
  selectedMcp.value = name
  refreshMcpDetail(name)
  mcpOpen.value = true
}

async function toggleTool(name: string, enabled: boolean) {
  toggling.value = true
  try {
    await setToolEnabled(name, enabled)
    ElMessage.success(enabled ? '已启用' : '已禁用')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '操作失败')
  } finally {
    toggling.value = false
  }
}

async function toggleSkill(name: string, enabled: boolean) {
  toggling.value = true
  try {
    await setSkillEnabled(name, enabled)
    ElMessage.success(enabled ? '已启用' : '已禁用')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '操作失败')
  } finally {
    toggling.value = false
  }
}

async function toggleMcp(name: string, enabled: boolean) {
  toggling.value = true
  try {
    await setMcpEnabled(name, enabled)
    ElMessage.success(enabled ? '已启用' : '已禁用')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '操作失败')
  } finally {
    toggling.value = false
  }
}

async function saveTool() {
  if (!toolDetail.value?.mutable) return
  saving.value = true
  try {
    const parameters = parseJson(toolForm.parametersJson, {})
    const headers = parseJson(toolForm.headersJson, {})
    await updateWebhookTool(toolDetail.value.name, {
      description: toolForm.description,
      webhook_url: toolForm.webhook_url,
      webhook_method: toolForm.webhook_method,
      timeout_sec: toolForm.timeout_sec,
      parameters,
      webhook_headers: headers,
    })
    ElMessage.success('已保存')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function removeTool() {
  if (!toolDetail.value?.mutable) return
  try {
    await ElMessageBox.confirm(`删除 Webhook 工具「${toolDetail.value.name}」？`, '确认', {
      type: 'warning',
    })
  } catch {
    return
  }
  deleting.value = true
  try {
    await deleteWebhookTool(toolDetail.value.name)
    selectedTool.value = ''
    toolDetail.value = null
    toolOpen.value = false
    ElMessage.success('已删除')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '删除失败')
  } finally {
    deleting.value = false
  }
}

async function saveSkill() {
  if (!skillDetail.value) return
  saving.value = true
  try {
    await updateSkill(skillDetail.value.name, {
      description: skillForm.description,
      body: skillForm.body,
      tools: splitCsv(skillForm.toolsText),
      mcp: splitCsv(skillForm.mcpText),
    })
    ElMessage.success('已保存')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function removeSkill() {
  if (!skillDetail.value) return
  try {
    await ElMessageBox.confirm(`删除 Skill「${skillDetail.value.name}」？`, '确认', { type: 'warning' })
  } catch {
    return
  }
  deleting.value = true
  try {
    await deleteSkill(skillDetail.value.name)
    selectedSkill.value = ''
    skillDetail.value = null
    skillOpen.value = false
    ElMessage.success('已删除')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '删除失败')
  } finally {
    deleting.value = false
  }
}

async function saveMcp() {
  if (!mcpDetail.value) return
  saving.value = true
  try {
    const args = parseJson<unknown[]>(mcpForm.argsJson, [])
    const env = parseJson<Record<string, string>>(mcpForm.envJson, {})
    await updateMcpServer(mcpDetail.value.name, {
      command: mcpForm.command,
      args,
      env,
    })
    ElMessage.success('已保存')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function doReconnect() {
  if (!mcpDetail.value) return
  reconnecting.value = true
  try {
    await reconnectMcp(mcpDetail.value.name)
    ElMessage.success('已触发重连')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '重连失败')
  } finally {
    reconnecting.value = false
  }
}

async function removeMcp() {
  if (!mcpDetail.value) return
  try {
    await ElMessageBox.confirm(`删除 MCP Server「${mcpDetail.value.name}」？`, '确认', { type: 'warning' })
  } catch {
    return
  }
  deleting.value = true
  try {
    await deleteMcpServer(mcpDetail.value.name)
    selectedMcp.value = ''
    mcpDetail.value = null
    mcpOpen.value = false
    ElMessage.success('已删除')
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '删除失败')
  } finally {
    deleting.value = false
  }
}

function openCreateTool() {
  newTool.name = ''
  newTool.description = ''
  newTool.webhook_url = ''
  newTool.parametersJson = '{"type":"object","properties":{}}'
  createToolOpen.value = true
}

function openCreateSkill() {
  newSkill.name = ''
  newSkill.description = ''
  newSkill.body = ''
  createSkillOpen.value = true
}

function openCreateMcp() {
  newMcp.name = ''
  newMcp.command = ''
  newMcp.argsJson = '[]'
  createMcpOpen.value = true
}

async function createTool() {
  if (!newTool.name.trim() || !newTool.webhook_url.trim()) {
    ElMessage.warning('名称与 Webhook URL 必填')
    return
  }
  saving.value = true
  try {
    const parameters = parseJson(newTool.parametersJson, {
      type: 'object',
      properties: {},
    })
    await createWebhookTool({
      name: newTool.name.trim(),
      description: newTool.description,
      webhook_url: newTool.webhook_url.trim(),
      parameters,
    })
    createToolOpen.value = false
    ElMessage.success('已创建')
    await reload()
    await selectTool(newTool.name.trim())
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '创建失败')
  } finally {
    saving.value = false
  }
}

async function createSkillItem() {
  if (!newSkill.name.trim()) {
    ElMessage.warning('名称必填')
    return
  }
  saving.value = true
  try {
    await createSkill({
      name: newSkill.name.trim(),
      description: newSkill.description,
      body: newSkill.body,
    })
    createSkillOpen.value = false
    ElMessage.success('已创建')
    await reload()
    await selectSkill(newSkill.name.trim())
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '创建失败')
  } finally {
    saving.value = false
  }
}

async function createMcpItem() {
  if (!newMcp.name.trim() || !newMcp.command.trim()) {
    ElMessage.warning('名称与 command 必填')
    return
  }
  saving.value = true
  try {
    const args = parseJson<unknown[]>(newMcp.argsJson, [])
    await createMcpServer({
      name: newMcp.name.trim(),
      command: newMcp.command.trim(),
      args,
    })
    createMcpOpen.value = false
    ElMessage.success('已创建')
    await reload()
    selectMcp(newMcp.name.trim())
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : '创建失败')
  } finally {
    saving.value = false
  }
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

.head-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

/* ---------------- Tabs + 搜索 ---------------- */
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
  font-size: 13px;
  line-height: 1.2;
  cursor: pointer;
  transition: all 0.12s;
}

.seg-btn:hover { color: var(--ink); }

.seg-btn.is-active {
  background: var(--bg);
  color: var(--ink);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

.seg-search { width: 220px; }

/* ---------------- 表格 ---------------- */
.page-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 24px;
}

.mono-name {
  font-family: var(--font-mono);
  font-size: 13px;
  font-weight: 500;
}

:deep(.el-table__row) { cursor: pointer; }

.on { color: var(--ok); font-size: 12.5px; }
.off { color: var(--muted-2); font-size: 12.5px; }
.dim { color: var(--muted-2); }
.err { color: var(--danger); font-size: 12.5px; }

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

/* ---------------- 抽屉表单 ---------------- */
.detail-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 4px;
}

.key {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--muted);
}

.field-label {
  display: block;
  margin: 16px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-2);
}

.num-input { width: 180px; }

:deep(.mono .el-textarea__inner) {
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 1.55;
}

.publish-row {
  display: flex;
  gap: 10px;
  margin-top: 16px;
  flex-wrap: wrap;
}

.d-desc {
  margin: 12px 0 0;
  color: var(--muted);
  font-size: 13px;
}

.code-block {
  margin: 12px 0 0;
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

.binds {
  margin-top: 12px;
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--muted);
}

@media (max-width: 640px) {
  .page-head,
  .seg-wrap { padding-left: 14px; padding-right: 14px; }
  .seg-wrap { flex-wrap: wrap; }
  .seg-search { width: 100%; }
  .page-body { padding: 12px 14px; }
  .page-foot { padding: 0 14px; }
}
</style>
