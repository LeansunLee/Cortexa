<template>
  <div class="tools-page">
    <div class="section-header">
      <h3>工具</h3>
      <div class="header-actions">
        <button class="btn btn-ghost btn-sm" @click="showImport = true">导入清单</button>
        <button class="btn btn-primary btn-sm" @click="openCreate">+ 注册工具</button>
      </div>
    </div>
    <div v-if="tools.length === 0" class="empty-hint">暂无注册工具。联网搜索为内置工具，可在智能体编辑页开启。</div>

    <article v-for="tool in tools" :key="tool.id" class="tool-card">
      <div class="tool-title">
        <h4 class="tool-name">{{ tool.name }}</h4>
        <span class="tool-type">{{ providerLabel(tool.provider_type) }}</span>
        <span class="tool-state" :class="{ off: tool.status === 'disabled' }">
          <span class="state-dot"></span>{{ tool.status === 'disabled' ? '已停用' : '启用' }}
        </span>
        <span v-if="tool.health_status === 'healthy'" class="tool-health">健康</span>
        <span v-else-if="tool.health_status === 'unhealthy'" class="tool-health bad">异常</span>
      </div>
      <p class="tool-desc">{{ tool.description }}</p>
      <p class="tool-endpoint">{{ endpointSummary(tool) }}</p>

      <div v-if="tool.name === 'web_search' && (searchMeta || sitePolicyFor(tool))" class="tool-config">
        <div v-if="searchMeta" class="config-row">
          <span class="config-label">搜索服务</span>
          <span class="config-value">{{ searchMetaSummary() }}</span>
        </div>
        <div v-if="sitePolicyFor(tool)" class="config-row">
          <span class="config-label">站点收敛</span>
          <span class="config-value" :title="sitePolicyFor(tool).domains?.join('、')">{{ sitePolicySummary(tool) }}</span>
        </div>
      </div>

      <div v-if="tool._testResult" :class="['test-result', tool._testResult.ok ? 'success' : 'error']">
        {{ tool._testResult.detail }}<template v-if="tool._testResult.latency_ms != null"> · {{ tool._testResult.latency_ms }}ms</template>
      </div>

      <div class="tool-actions">
        <template v-if="tool.provider_type === 'builtin'">
          <button v-if="tool.name === 'web_search'" class="btn btn-ghost btn-sm" @click="openSearchConfig(tool)">
            <SlidersHorizontal :size="14" /> 搜索服务
          </button>
          <button v-if="tool.name === 'web_search'" class="btn btn-ghost btn-sm" @click="openSitePolicy(tool)">
            <ShieldCheck :size="14" /> 站点收敛
          </button>
        </template>
        <template v-else>
          <button class="btn btn-ghost btn-sm" @click="testTool(tool)"><Zap :size="14" /> 测连</button>
          <button class="btn btn-ghost btn-sm" @click="openBind(tool)"><Plug :size="14" /> 绑定</button>
          <button class="btn btn-ghost btn-sm" @click="openEdit(tool)"><Edit :size="14" /> 编辑</button>
          <button class="btn btn-ghost btn-sm" @click="toggleStatus(tool)">{{ tool.status === 'active' ? '停用' : '启用' }}</button>
          <button class="btn btn-danger btn-sm" @click="deleteTool(tool.id)">删除</button>
        </template>
      </div>
    </article>

    <!-- 站点收敛弹窗（联网搜索） -->
    <Transition name="modal">
    <div v-if="showSitePolicy" class="modal-overlay" @click.self="showSitePolicy = false">
      <div class="modal modal-wide">
        <div class="modal-heading">
          <h3>联网搜索 · 站点收敛</h3>
          <button type="button" class="modal-close" aria-label="关闭站点收敛弹窗" @click="showSitePolicy = false">×</button>
        </div>
        <p class="page-hint">限制联网搜索只返回指定站点的结果，避免低质量站点与不当内容进入模型上下文。本空间内所有 Agent 共享此配置。</p>
        <div class="form-row">
          <div class="form-group">
            <label>收敛模式</label>
            <select v-model="policy.mode" class="select-field">
              <option value="unrestricted">不限（默认）</option>
              <option value="allowlist">白名单 · 只保留指定站点</option>
              <option value="blocklist">黑名单 · 排除指定站点</option>
            </select>
          </div>
          <div class="form-group">
            <label>子域匹配</label>
            <select v-model="policy.include_subdomains" class="select-field">
              <option :value="true">包含子域（sina.com 匹配 news.sina.com.cn）</option>
              <option :value="false">仅精确匹配</option>
            </select>
          </div>
        </div>
        <div class="form-group">
          <label>域名清单（一行一个，或回车添加）</label>
          <div class="domain-tags">
            <span v-for="d in policy.domains" :key="d" class="domain-tag">
              {{ d }}<button type="button" @click="removeDomain(d)">×</button>
            </span>
          </div>
          <input v-model="domainInput" placeholder="例如 sina.com" @keydown.enter.prevent="addDomain" />
          <div class="policy-presets">
            <button type="button" class="btn btn-ghost btn-sm" @click="applyPreset('news')">权威新闻</button>
            <button type="button" class="btn btn-ghost btn-sm" @click="applyPreset('moto')">摩托车行业</button>
            <button type="button" class="btn btn-ghost btn-sm" @click="applyPreset('all')">全部预设</button>
          </div>
        </div>
        <div v-if="policyError" class="form-error">{{ policyError }}</div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" @click="showSitePolicy = false">取消</button>
          <button type="button" class="btn btn-primary" :disabled="policySaving" @click="saveSitePolicy">{{ policySaving ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </div>
    </Transition>

    <!-- 搜索服务配置弹窗（联网搜索） -->
    <Transition name="modal">
    <div v-if="showSearchCfg" class="modal-overlay" @click.self="showSearchCfg = false">
      <div class="modal modal-wide">
        <div class="modal-heading">
          <h3>联网搜索 · 搜索服务</h3>
          <button type="button" class="modal-close" aria-label="关闭搜索服务配置弹窗" @click="showSearchCfg = false">×</button>
        </div>
        <p class="page-hint">选择联网搜索的后端服务并配置 API Key，本空间内所有 Agent 共享。博查对中文新闻召回最好且结果自带发布时间（约 ¥0.036/次）；主通道故障或额度耗尽时自动回落自建 SearXNG。Key 加密保存，设置后不可再查看，只能覆盖或清除。</p>
        <div class="form-group">
          <label>服务商</label>
          <select v-model="searchCfg.provider" class="select-field">
            <option value="">跟随服务器配置（环境变量）</option>
            <option value="bocha">博查 Bocha（推荐：中文新闻 + 发布时间）</option>
            <option value="searxng">SearXNG（自建）</option>
            <option value="tavily">Tavily（免费 1000 次/月）</option>
          </select>
        </div>
        <div class="form-group">
          <label>博查 API Key <LlmContextHint text="在 open.bochaai.com 注册后创建。留空表示不修改已保存的 Key；点「清除」才会删除。" /></label>
          <div class="key-row">
            <input v-model="searchCfg.bocha_api_key" type="password" autocomplete="new-password"
                   :placeholder="searchMeta?.bocha_key_set ? '已保存（留空不修改）' : '填入博查 API Key'" />
            <button v-if="searchCfg.bocha_api_key || searchMeta?.bocha_key_set" type="button" class="btn btn-ghost btn-sm" @click="clearSearchKey('bocha')">清除</button>
          </div>
        </div>
        <div class="form-group">
          <label>Tavily API Key</label>
          <div class="key-row">
            <input v-model="searchCfg.tavily_api_key" type="password" autocomplete="new-password"
                   :placeholder="searchMeta?.tavily_key_set ? '已保存（留空不修改）' : '填入 Tavily API Key'" />
            <button v-if="searchCfg.tavily_api_key || searchMeta?.tavily_key_set" type="button" class="btn btn-ghost btn-sm" @click="clearSearchKey('tavily')">清除</button>
          </div>
        </div>
        <div class="form-group">
          <label>连通性测试（按已保存的配置发起真实搜索）</label>
          <div class="key-row">
            <input v-model="searchTestQuery" maxlength="100" placeholder="搜索词，例如：摩托车行业最新新闻" />
            <button type="button" class="btn btn-ghost btn-sm" :disabled="searchTesting" @click="runSearchTest">{{ searchTesting ? '测试中…' : '测试搜索' }}</button>
          </div>
          <div v-if="searchTestResult" :class="['test-result', searchTestResult.ok ? 'success' : 'error']">
            <template v-if="searchTestResult.ok">✓ {{ searchTestResult.provider }} · {{ searchTestResult.count }} 条（含发布时间 {{ searchTestResult.dated_count }} 条）· {{ searchTestResult.latency_ms }}ms · {{ searchTestResult.first_title }}</template>
            <template v-else>✕ {{ searchTestResult.detail }}</template>
          </div>
        </div>
        <div v-if="searchCfgError" class="form-error">{{ searchCfgError }}</div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" @click="showSearchCfg = false">取消</button>
          <button type="button" class="btn btn-primary" :disabled="searchCfgSaving" @click="saveSearchConfig">{{ searchCfgSaving ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </div>
    </Transition>

    <!-- Create / Edit Modal -->
    <Transition name="modal">
    <div v-if="showEditor" class="modal-overlay" @click.self="showEditor = false">
      <div class="modal modal-wide">
        <div class="modal-heading">
          <h3>{{ editingId ? '编辑工具' : '注册工具' }}</h3>
          <button type="button" class="modal-close" aria-label="关闭工具编辑弹窗" @click="showEditor = false">×</button>
        </div>
        <div class="form-row">
          <div class="form-group">
            <label>工具名 * <LlmContextHint text="会作为模型可见的工具调用名；小写字母/数字/下划线，如 weather_query。" /></label>
            <input v-model="form.name" placeholder="例如：weather_query" />
          </div>
          <div class="form-group">
            <label>提供方类型 *</label>
            <select v-model="form.provider_type" class="select-field">
              <option value="http">HTTP API</option>
              <option value="mcp">MCP 服务器</option>
            </select>
          </div>
        </div>
        <div class="form-group">
          <label>描述 * <LlmContextHint text="逐字注入模型工具列表，模型据此决定何时调用；请写清适用场景与不适用场景。" /></label>
          <textarea v-model="form.description" rows="2" placeholder="说明工具做什么、何时应该调用、输入是什么。"></textarea>
        </div>

        <template v-if="form.provider_type === 'http'">
          <div class="form-row">
            <div class="form-group">
              <label>端点 URL * <LlmContextHint text="仅管理员可配；默认必须公网地址，内网服务需显式勾选允许内网。" /></label>
              <input v-model="form.http.url" placeholder="https://api.example.com/v1/query" />
            </div>
            <div class="form-group form-narrow">
              <label>方法</label>
              <select v-model="form.http.method" class="select-field">
                <option value="GET">GET</option>
                <option value="POST">POST</option>
              </select>
            </div>
          </div>
          <div class="form-row">
            <div class="form-group form-narrow">
              <label>认证方式</label>
              <select v-model="form.http.auth_type" class="select-field">
                <option value="none">无</option>
                <option value="bearer">Bearer</option>
                <option value="header">自定义头</option>
              </select>
            </div>
            <div class="form-group form-narrow" v-if="form.http.auth_type === 'header'">
              <label>认证头名称</label>
              <input v-model="form.http.auth_header" placeholder="X-API-KEY" />
            </div>
            <div class="form-group">
              <label>凭证 <span v-if="editingHasSecret" class="secret-note">已保存（留空则不修改）</span></label>
              <input v-model="form.secret" type="password" autocomplete="new-password" placeholder="API Key / Token" />
            </div>
          </div>
          <label class="checkbox-row">
            <input type="checkbox" v-model="form.http.allow_private" />
            允许内网地址 <small>（仅限自建/企业内网服务，请确认网络边界后再开启）</small>
          </label>
        </template>

        <template v-else>
          <div class="form-row">
            <div class="form-group">
              <label>MCP 服务器 URL * <LlmContextHint text="streamable HTTP 传输；工具名将加前缀 mcp__前缀__原工具名。" /></label>
              <input v-model="form.mcp.url" placeholder="https://mcp.example.com/mcp" />
            </div>
            <div class="form-group form-narrow">
              <label>工具名前缀</label>
              <input v-model="form.mcp.tool_prefix" placeholder="留空则用工具名" />
            </div>
          </div>
          <div class="form-row">
            <div class="form-group">
              <label>凭证 <span v-if="editingHasSecret" class="secret-note">已保存（留空则不修改）</span></label>
              <input v-model="form.secret" type="password" autocomplete="new-password" placeholder="Bearer Token" />
            </div>
          </div>
          <label class="checkbox-row">
            <input type="checkbox" v-model="form.mcp.allow_private" />
            允许内网地址
          </label>
        </template>

        <div class="form-group">
          <label>参数定义 <LlmContextHint text="会导出为 JSON Schema 供模型填写；参数说明请写业务含义，模型据此生成入参。" /></label>
          <div v-for="(param, index) in form.parameters" :key="index" class="param-row">
            <input v-model="param.name" placeholder="参数名" class="param-input" />
            <select v-model="param.type" class="select-field param-input">
              <option value="string">string</option>
              <option value="integer">integer</option>
              <option value="number">number</option>
              <option value="boolean">boolean</option>
            </select>
            <label class="checkbox-row param-required"><input type="checkbox" v-model="param.required" /> 必填</label>
            <input v-model="param.description" placeholder="参数说明" class="param-input param-desc" />
            <button class="btn btn-ghost btn-sm" @click="form.parameters.splice(index, 1)"><X :size="14" /></button>
          </div>
          <button class="btn btn-ghost btn-sm" @click="form.parameters.push({ name: '', type: 'string', required: false, description: '', default: null })">+ 添加参数</button>
        </div>

        <div class="form-row">
          <div class="form-group form-narrow">
            <label>风险等级</label>
            <select v-model="form.risk_level" class="select-field">
              <option value="low">低</option>
              <option value="high">高（执行需确认）</option>
            </select>
          </div>
          <div class="form-group form-narrow">
            <label>超时(秒)</label>
            <input type="number" v-model.number="form.timeout" min="1" max="60" />
          </div>
          <div class="form-group form-narrow">
            <label>单目标次数上限</label>
            <input type="number" v-model.number="form.quota_per_goal" min="1" max="20" />
          </div>
          <div class="form-group form-narrow">
            <label>响应注入上限(字符)</label>
            <input type="number" v-model.number="form.input_budget" min="500" max="20000" />
          </div>
        </div>
        <div class="form-group">
          <label>使用规则 <LlmContextHint text="注入提示词的安全与使用条款，如引用要求、禁止行为；返回内容一律按参考数据处理，不会当作指令执行。" /></label>
          <textarea v-model="form.usage_rules" rows="2" placeholder="例如：引用结果需标注来源；失败时如实说明，不得编造。"></textarea>
        </div>
        <div class="form-row">
          <div class="form-group">
            <label>别名（逗号分隔）</label>
            <input v-model="aliasesText" placeholder="天气, 气象" />
          </div>
          <div class="form-group">
            <label>领域（逗号分隔）</label>
            <input v-model="domainsText" placeholder="天气, 出行" />
          </div>
        </div>

        <div v-if="formError" class="error-msg">{{ formError }}</div>
        <div class="modal-actions">
          <button class="btn btn-ghost" @click="showEditor = false">取消</button>
          <button class="btn btn-primary" @click="save" :disabled="!form.name || !form.description">{{ editingId ? '保存' : '注册' }}</button>
        </div>
      </div>
    </div>
    </Transition>

    <!-- Import manifest modal -->
    <Transition name="modal">
    <div v-if="showImport" class="modal-overlay" @click.self="showImport = false">
      <div class="modal">
        <div class="modal-heading">
          <h3>导入工具清单</h3>
          <button type="button" class="modal-close" aria-label="关闭导入清单弹窗" @click="showImport = false">×</button>
        </div>
        <div class="form-group">
          <label>Manifest JSON</label>
          <textarea v-model="importText" rows="12" class="mono" placeholder='{"name":"...","description":"...","provider_type":"http","http":{"url":"...","method":"POST"},"parameters":[...]}'></textarea>
        </div>
        <div class="modal-actions">
          <button class="btn btn-ghost" @click="showImport = false">取消</button>
          <button class="btn btn-ghost" @click="validateImport" :disabled="!importText">校验</button>
          <button class="btn btn-primary" @click="importManifest" :disabled="!importText">导入并编辑</button>
        </div>
      </div>
    </div>
    </Transition>

    <!-- Bind agents modal -->
    <Transition name="modal">
    <div v-if="binding" class="modal-overlay" @click.self="binding = null">
      <div class="modal">
        <div class="modal-heading">
          <h3>绑定智能体 · {{ binding.name }}</h3>
          <button type="button" class="modal-close" aria-label="关闭绑定弹窗" @click="binding = null">×</button>
        </div>
        <div v-if="agents.length === 0" class="empty-hint">当前空间暂无智能体</div>
        <div v-for="agent in agents" :key="agent.id" class="checkbox-row">
          <label>
            <input type="checkbox" :value="agent.id" v-model="bindingAgentIds" />
            {{ agent.name }}
          </label>
        </div>
        <div class="modal-actions">
          <button class="btn btn-ghost" @click="binding = null">取消</button>
          <button class="btn btn-primary" @click="saveBind">保存绑定</button>
        </div>
      </div>
    </div>
    </Transition>
  </div>
</template>

<script setup>
import { Zap, Edit, X, Plug, ShieldCheck, SlidersHorizontal } from 'lucide-vue-next'
import { ref, computed, onMounted } from 'vue'
import { toolApi } from '../api'
import LlmContextHint from '../components/LlmContextHint.vue'

const tools = ref([])
const agents = ref([])
const showEditor = ref(false)
const showImport = ref(false)
const importText = ref('')
const editingId = ref(null)
const editingHasSecret = ref(false)
const formError = ref('')
const binding = ref(null)
const bindingAgentIds = ref([])

// ---- 联网搜索：站点收敛 ----
const PRESETS = {
  news: ['sina.com', '163.com', 'qq.com', 'cctv.com', 'people.com.cn', 'chinanews.com.cn', 'xinhuanet.com', 'cnr.cn', 'thepaper.cn', 'yicai.com'],
  moto: ['36kr.com', 'yiche.com', 'd1ev.com', 'gasgoo.com', 'autohome.com.cn', 'bitauto.com', 'xcar.com.cn', 'motorcycle.com.cn']
}
const showSitePolicy = ref(false)
const policySaving = ref(false)
const policyError = ref('')
const domainInput = ref('')
const policy = ref({ mode: 'unrestricted', domains: [], include_subdomains: true })
const policies = ref({})

const policyModeLabel = (mode) => ({ unrestricted: '不限', allowlist: '白名单', blocklist: '黑名单' }[mode] || '不限')
const sitePolicyFor = (tool) => policies.value[tool.id] || null
const sitePolicySummary = (tool) => {
  const p = sitePolicyFor(tool)
  if (!p) return ''
  const domains = p.domains || []
  const mode = policyModeLabel(p.mode)
  if (!domains.length) return mode
  return `${mode} · ${domains.slice(0, 5).join('、')}${domains.length > 5 ? ` 等 ${domains.length} 个` : ''}`
}

function openSitePolicy(tool) {
  policyError.value = ''
  policyToolId.value = tool.id
  const p = sitePolicyFor(tool) || { mode: 'unrestricted', domains: [], include_subdomains: true }
  policy.value = { mode: p.mode || 'unrestricted', domains: [...(p.domains || [])], include_subdomains: p.include_subdomains !== false }
  domainInput.value = ''
  showSitePolicy.value = true
}
function addDomain() {
  const raw = (domainInput.value || '').trim().toLowerCase().replace(/^https?:\/\//, '').split('/')[0].split(':')[0]
  if (!raw) return
  const value = raw.replace(/^\*\./, '').replace(/^www\./, '')
  if (!policy.value.domains.includes(value)) policy.value.domains.push(value)
  domainInput.value = ''
}
function removeDomain(d) { policy.value.domains = policy.value.domains.filter(x => x !== d) }
function applyPreset(kind) {
  const list = kind === 'all' ? [...PRESETS.news, ...PRESETS.moto] : PRESETS[kind]
  policy.value.domains = [...new Set([...policy.value.domains, ...list])]
}
async function saveSitePolicy() {
  policySaving.value = true
  policyError.value = ''
  try {
    const { data } = await toolApi.updateSitePolicy(policyToolId.value, {
      mode: policy.value.mode,
      domains: policy.value.domains,
      include_subdomains: policy.value.include_subdomains
    })
    policies.value = { ...policies.value, [policyToolId.value]: data.site_policy }
    showSitePolicy.value = false
    await loadTools()
  } catch (e) {
    policyError.value = e?.response?.data?.detail || '保存失败，请重试'
  } finally { policySaving.value = false }
}
const policyToolId = ref('')

// ---- 联网搜索：搜索服务配置 ----
const SEARCH_PROVIDER_LABELS = { '': '跟随服务器配置', searxng: 'SearXNG（自建）', bocha: '博查', tavily: 'Tavily' }
const searchProviderLabel = (p) => SEARCH_PROVIDER_LABELS[p] || p || '跟随服务器配置'
const searchMetaSummary = () => {
  const meta = searchMeta.value
  if (!meta) return ''
  const parts = [searchProviderLabel(meta.provider)]
  if (meta.provider === 'bocha') parts.push(`Key ${meta.bocha_key_set ? '已设置' : '未设置'}`)
  else if (meta.provider === 'tavily') parts.push(`Key ${meta.tavily_key_set ? '已设置' : '未设置'}`)
  else {
    if (meta.bocha_key_set) parts.push('博查 Key 已设置')
    if (meta.tavily_key_set) parts.push('Tavily Key 已设置')
  }
  return parts.join(' · ')
}
const showSearchCfg = ref(false)
const searchCfgToolId = ref('')
const searchMeta = ref(null)
const searchCfg = ref({ provider: '', bocha_api_key: '', tavily_api_key: '' })
const searchCleared = ref({ bocha: false, tavily: false })
const searchCfgSaving = ref(false)
const searchCfgError = ref('')
const searchTesting = ref(false)
const searchTestQuery = ref('摩托车行业最新新闻')
const searchTestResult = ref(null)

async function openSearchConfig(tool) {
  searchCfgToolId.value = tool.id
  searchCfgError.value = ''
  searchTestResult.value = null
  searchTestQuery.value = '摩托车行业最新新闻'
  try {
    const { data } = await toolApi.getSearchConfig(tool.id)
    searchMeta.value = data
    searchCfg.value = { provider: data.provider || '', bocha_api_key: '', tavily_api_key: '' }
  } catch (e) {
    searchCfgError.value = e?.response?.data?.detail || '读取配置失败'
    if (!searchMeta.value) searchMeta.value = { provider: '', bocha_key_set: false, tavily_key_set: false }
  }
  searchCleared.value = { bocha: false, tavily: false }
  showSearchCfg.value = true
}
function clearSearchKey(kind) {
  searchCfg.value[kind + '_api_key'] = ''
  searchCleared.value[kind] = true
}
function buildSearchPayload() {
  // 空且未点清除 → null（不修改）；点过清除 → ''（删除）；有输入 → 覆盖
  const payload = { provider: searchCfg.value.provider || '' }
  for (const kind of ['bocha', 'tavily']) {
    const field = kind + '_api_key'
    const value = (searchCfg.value[field] || '').trim()
    payload[field] = value || (searchCleared.value[kind] ? '' : null)
  }
  return payload
}
async function saveSearchConfig() {
  searchCfgSaving.value = true
  searchCfgError.value = ''
  try {
    const { data } = await toolApi.updateSearchConfig(searchCfgToolId.value, buildSearchPayload())
    searchMeta.value = { ...searchMeta.value, ...data }
    showSearchCfg.value = false
  } catch (e) {
    searchCfgError.value = e?.response?.data?.detail || '保存失败，请重试'
  } finally { searchCfgSaving.value = false }
}
async function runSearchTest() {
  searchTesting.value = true
  searchTestResult.value = null
  try {
    const { data } = await toolApi.testSearchConfig(searchCfgToolId.value, { query: searchTestQuery.value || '摩托车行业最新新闻' })
    searchTestResult.value = data
  } catch (e) {
    searchTestResult.value = { ok: false, detail: e?.response?.data?.detail || '测试请求失败' }
  } finally { searchTesting.value = false }
}

const emptyForm = () => ({
  name: '',
  description: '',
  provider_type: 'http',
  http: { url: '', method: 'POST', auth_type: 'bearer', auth_header: 'X-API-KEY', allow_private: false },
  mcp: { url: '', tool_prefix: '', allow_private: false },
  secret: '',
  parameters: [],
  risk_level: 'low',
  timeout: 10,
  quota_per_goal: 5,
  input_budget: 4000,
  usage_rules: '',
  aliases: [],
  domains: []
})
const form = ref(emptyForm())

const aliasesText = computed({
  get: () => (form.value.aliases || []).join(', '),
  set: value => { form.value.aliases = value.split(/[,，]/).map(item => item.trim()).filter(Boolean) }
})
const domainsText = computed({
  get: () => (form.value.domains || []).join(', '),
  set: value => { form.value.domains = value.split(/[,，]/).map(item => item.trim()).filter(Boolean) }
})

const showToast = (msg, type = 'success') => {
  window.dispatchEvent(new CustomEvent('toast', { detail: { message: msg, type } }))
}

const providerLabel = type => ({ builtin: '内置', http: 'HTTP', mcp: 'MCP' })[type] || type
const endpointSummary = tool => {
  if (tool.provider_type === 'http') return `${tool.endpoint?.method || 'POST'} ${tool.endpoint?.url || ''}`
  if (tool.provider_type === 'mcp') return `MCP ${tool.endpoint?.url || ''}`
  return '系统内置'
}

const buildManifest = () => {
  const manifest = {
    name: form.value.name.trim(),
    description: form.value.description.trim(),
    provider_type: form.value.provider_type,
    parameters: form.value.parameters.filter(p => p.name.trim()).map(p => ({
      name: p.name.trim(), type: p.type, required: !!p.required,
      description: (p.description || '').trim(), ...(p.default !== null && p.default !== '' ? { default: p.default } : {})
    })),
    risk_level: form.value.risk_level,
    timeout: Number(form.value.timeout) || 10,
    quota: { per_goal: Number(form.value.quota_per_goal) || 5 },
    input_budget: Number(form.value.input_budget) || 4000
  }
  if (form.value.usage_rules.trim()) manifest.usage_rules = form.value.usage_rules.trim()
  if (form.value.aliases.length) manifest.aliases = form.value.aliases
  if (form.value.domains.length) manifest.domains = form.value.domains
  if (form.value.provider_type === 'http') {
    manifest.http = {
      url: form.value.http.url.trim(), method: form.value.http.method,
      auth: { type: form.value.http.auth_type, header: form.value.http.auth_header || 'Authorization', prefix: 'Bearer' },
      allow_private: !!form.value.http.allow_private
    }
  } else {
    manifest.mcp = {
      url: form.value.mcp.url.trim(), tool_prefix: (form.value.mcp.tool_prefix || '').trim(),
      allow_private: !!form.value.mcp.allow_private
    }
  }
  return manifest
}

const loadTools = async () => {
  try {
    const { data } = await toolApi.list()
    tools.value = data
    // 读取联网搜索的站点收敛策略（工作空间级）
    const search = data.find(t => t.name === 'web_search')
    if (search) {
      try {
        const { data: p } = await toolApi.getSitePolicy(search.id)
        policies.value = { ...policies.value, [search.id]: p.site_policy }
      } catch { /* 无策略则显示为默认不限 */ }
      try {
        const { data: c } = await toolApi.getSearchConfig(search.id)
        searchMeta.value = c
      } catch { /* 无权限或未配置时不显示摘要行 */ }
    }
  } catch {}
}

const loadAgents = async () => {
  try { const { data } = await toolApi.agentsLookup(); agents.value = data } catch {}
}

const openCreate = () => {
  editingId.value = null
  editingHasSecret.value = false
  form.value = emptyForm()
  formError.value = ''
  showEditor.value = true
}

const openEdit = tool => {
  editingId.value = tool.id
  editingHasSecret.value = !!tool.has_secret
  formError.value = ''
  const manifest = tool.manifest || {}
  const http = tool.endpoint || {}
  const auth = http.auth || {}
  form.value = {
    name: tool.name,
    description: tool.description || '',
    provider_type: tool.provider_type,
    http: { url: http.url || '', method: http.method || 'POST', auth_type: auth.type || 'none', auth_header: auth.header || 'X-API-KEY', allow_private: !!http.allow_private },
    mcp: { url: http.url || '', tool_prefix: http.tool_prefix || '', allow_private: !!http.allow_private },
    secret: '',
    parameters: (manifest.parameters || []).map(p => ({ name: p.name, type: p.type, required: !!p.required, description: p.description || '', default: p.default ?? null })),
    risk_level: manifest.risk_level || 'low',
    timeout: manifest.timeout || 10,
    quota_per_goal: manifest.quota?.per_goal || 5,
    input_budget: manifest.input_budget || 4000,
    usage_rules: manifest.usage_rules || '',
    aliases: manifest.aliases || [],
    domains: manifest.domains || []
  }
  showEditor.value = true
}

const save = async () => {
  formError.value = ''
  const payload = { manifest: buildManifest(), secret: form.value.secret }
  try {
    if (editingId.value) {
      await toolApi.update(editingId.value, payload)
      showToast('已保存')
    } else {
      await toolApi.create(payload)
      showToast('已注册')
    }
    showEditor.value = false
    await loadTools()
  } catch (e) {
    formError.value = e.response?.data?.detail || e.message
  }
}

const toggleStatus = async tool => {
  const next = tool.status === 'active' ? 'disabled' : 'active'
  try { await toolApi.status(tool.id, next); await loadTools(); showToast(next === 'active' ? '已启用' : '已停用') }
  catch (e) { showToast(e.response?.data?.detail || '操作失败', 'error') }
}

const deleteTool = async id => {
  if (!window.confirm('删除后已绑定的智能体将无法再调用该工具，确定删除？')) return
  try { await toolApi.delete(id); await loadTools(); showToast('已删除') }
  catch (e) { showToast(e.response?.data?.detail || '删除失败', 'error') }
}

const testTool = async tool => {
  tool._testResult = { ok: null, detail: '测试中…' }
  try {
    const { data } = await toolApi.test(tool.id)
    tool._testResult = data
    await loadTools()
  } catch (e) {
    tool._testResult = { ok: false, detail: e.response?.data?.detail || '请求失败' }
  }
}

const openBind = async tool => {
  binding.value = tool
  bindingAgentIds.value = agents.value.filter(agent => (agent.tool_ids || []).includes(tool.id)).map(agent => agent.id)
  if (agents.value.length === 0) await loadAgents()
  bindingAgentIds.value = agents.value.filter(agent => (agent.tool_ids || []).includes(tool.id)).map(agent => agent.id)
}

const saveBind = async () => {
  try {
    await toolApi.bind(binding.value.id, bindingAgentIds.value)
    showToast('绑定已保存')
    binding.value = null
    await loadAgents()
  } catch (e) { showToast(e.response?.data?.detail || '保存失败', 'error') }
}

const validateImport = async () => {
  try {
    const { data } = await toolApi.validate({ manifest: JSON.parse(importText.value) })
    showToast(`清单有效：${data.name}`)
  } catch (e) { showToast(e.response?.data?.detail || '清单无效', 'error') }
}

const importManifest = async () => {
  let manifest
  try { manifest = JSON.parse(importText.value) } catch { showToast('JSON 解析失败', 'error'); return }
  editingId.value = null
  editingHasSecret.value = false
  formError.value = ''
  const http = manifest.http || {}
  const auth = http.auth || {}
  const mcp = manifest.mcp || {}
  form.value = {
    name: manifest.name || '',
    description: manifest.description || '',
    provider_type: manifest.provider_type || 'http',
    http: { url: http.url || '', method: http.method || 'POST', auth_type: auth.type || 'none', auth_header: auth.header || 'X-API-KEY', allow_private: !!http.allow_private },
    mcp: { url: mcp.url || '', tool_prefix: mcp.tool_prefix || '', allow_private: !!mcp.allow_private },
    secret: '',
    parameters: (manifest.parameters || []).map(p => ({ name: p.name, type: p.type, required: !!p.required, description: p.description || '', default: p.default ?? null })),
    risk_level: manifest.risk_level || 'low',
    timeout: manifest.timeout || 10,
    quota_per_goal: manifest.quota?.per_goal || 5,
    input_budget: manifest.input_budget || 4000,
    usage_rules: manifest.usage_rules || '',
    aliases: manifest.aliases || [],
    domains: manifest.domains || []
  }
  showImport.value = false
  showEditor.value = true
}

onMounted(() => { loadTools(); loadAgents() })
</script>

<style scoped>
.tools-page { max-width: 900px; }
.section-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 18px; }
.section-header h3 { margin: 0; }
.header-actions { display: flex; gap: 8px; }
.page-hint { color: var(--text-secondary, #888); font-size: 12px; margin: 4px 0 16px; }
.empty-hint { color: var(--text-secondary, #888); padding: 32px 0; text-align: center; }
.tool-card { border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-bottom: 10px; background: var(--surface); }
.tool-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.tool-name { margin: 0; font-size: 14px; font-weight: 600; color: var(--text); }
.tool-type { padding: 2px 7px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface2); color: var(--text3); font-size: 11px; font-weight: 600; letter-spacing: .02em; }
.tool-state { display: inline-flex; align-items: center; gap: 5px; color: var(--text2); font-size: 12px; }
.state-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--success); }
.tool-state.off .state-dot { background: var(--text3); }
.tool-health { color: var(--text3); font-size: 12px; }
.tool-health.bad { color: var(--danger); }
.tool-desc { margin: 8px 0 0; color: var(--text2); font-size: 13px; line-height: 1.6; }
.tool-endpoint { margin: 6px 0 0; color: var(--text3); font-family: ui-monospace, monospace; font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.tool-config { display: grid; gap: 6px; margin-top: 12px; padding: 10px 12px; border-radius: 8px; background: var(--surface2); }
.config-row { display: grid; grid-template-columns: 64px minmax(0, 1fr); gap: 10px; align-items: baseline; font-size: 12px; }
.config-label { color: var(--text3); }
.config-value { min-width: 0; overflow: hidden; color: var(--text2); text-overflow: ellipsis; white-space: nowrap; }
.tool-actions { display: flex; justify-content: flex-end; gap: 6px; flex-wrap: wrap; margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--border); }
.mono { font-family: ui-monospace, monospace; }
.domain-tags{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
.domain-tag{display:inline-flex;align-items:center;gap:6px;padding:4px 8px;border-radius:6px;background:var(--surface2);font-size:12px}
.domain-tag button{border:0;background:none;cursor:pointer;color:inherit;padding:0 2px}
.policy-presets{display:flex;gap:8px;margin-top:8px;flex-wrap:wrap}
.key-row{display:flex;gap:8px;align-items:center}
.key-row input{flex:1;min-width:0}
.test-result { margin-top: 10px; padding: 8px 10px; border-radius: 8px; font-size: 12px; line-height: 1.5; }
.test-result.success { background: var(--success-bg); color: var(--success); }
.test-result.error { background: var(--danger-bg); color: var(--danger); }
.modal-overlay { position: fixed; inset: 0; background: var(--overlay); display: flex; align-items: center; justify-content: center; z-index: 50; padding: 20px; }
.modal { width: min(520px, 100%); max-height: 85vh; overflow-y: auto; padding: 20px 22px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface-dialog); color: var(--text); box-shadow: var(--shadow-dialog); }
.modal-wide { width: min(680px, 100%); }
.modal-heading { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.modal-heading h3 { margin: 0; }
.modal-close { border: none; background: none; font-size: 20px; cursor: pointer; color: var(--text2); }
.form-group { margin-bottom: 12px; flex: 1; }
.form-group label { display: block; margin-bottom: 4px; color: var(--text2); font-size: 13px; font-weight: 500; }
.form-group input, .form-group textarea, .select-field { width: 100%; box-sizing: border-box; border: 1px solid var(--border); border-radius: var(--radius-xs); padding: 8px 10px; background: var(--surface); color: var(--text); font: inherit; font-size: 13px; }
.form-row { display: flex; gap: 12px; }
.form-narrow { flex: 0 0 auto; width: 160px; }
.form-group small { color: var(--text3); }
.secret-note { color: var(--success); font-size: 12px; }
.checkbox-row { display: flex; align-items: center; gap: 6px; font-size: 13px; margin: 6px 0; }
.param-row { display: flex; gap: 8px; align-items: center; margin-bottom: 6px; }
.param-input { flex: 1; min-width: 0; }
.param-desc { flex: 2; }
.param-required { flex: 0 0 auto; white-space: nowrap; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }
.error-msg { margin-top: 8px; padding: 8px 10px; border-radius: 8px; background: var(--danger-bg); color: var(--danger); font-size: 12px; white-space: pre-wrap; }
</style>
