<template>
  <div class="plugins-page">
    <template v-if="!slug">
      <p v-if="listError" class="error" role="alert">
        {{ listError }}
        <button class="btn btn-ghost btn-sm" @click="loadList">重试</button>
      </p>
      <p v-if="listLoading" class="hint">正在加载插件…</p>
      <template v-else>
        <div v-if="plugins.length" class="plugin-grid">
          <article v-for="item in plugins" :key="item.slug" class="card plugin-card">
            <div class="plugin-head">
              <h3>{{ item.name }}</h3>
              <span class="badge badge-info">{{ kindLabels[item.kind] || item.kind }}</span>
            </div>
            <p class="plugin-desc">{{ item.description }}</p>
            <div class="plugin-foot">
              <button class="btn btn-primary btn-sm" @click="open(item.slug)">查看见展</button>
            </div>
          </article>
        </div>
        <p v-else class="empty-state">
          当前工作空间没有可见的插件。插件由管理员在 plugins.yaml 中登记，并按角色权限开放。
        </p>
      </template>
    </template>

    <template v-else>
      <PageHeader>
        <button class="btn btn-ghost" @click="goList">返回列表</button>
        <button class="btn btn-primary" :disabled="loading" @click="loadOverview">
          {{ loading ? '加载中…' : '刷新' }}
        </button>
      </PageHeader>

      <p v-if="error" class="error" role="alert">{{ error }}</p>

      <template v-if="overview">
        <div class="plugin-title">
          <h2>{{ overview.plugin.name }}</h2>
          <p class="plugin-desc">{{ overview.plugin.description }}</p>
          <p class="meta">数据源：{{ overview.plugin.source || '无' }} · 取数时间：{{ formatTime(overview.generated_at) }}</p>
        </div>

        <div v-if="overview.plugin.embed" class="tabs" role="tablist">
          <button class="tab" :class="{ active: tab === 'data' }" role="tab" :aria-selected="tab === 'data'" @click="tab = 'data'">进展数据</button>
          <button class="tab" :class="{ active: tab === 'page' }" role="tab" :aria-selected="tab === 'page'" @click="tab = 'page'">
            {{ overview.plugin.embed.label }}
          </button>
        </div>

        <div v-if="tab === 'page' && overview.plugin.embed" class="embed-wrap">
          <iframe
            class="embed-frame"
            :src="overview.plugin.embed.url"
            :title="overview.plugin.embed.label"
            referrerpolicy="no-referrer"
            loading="lazy"
          ></iframe>
        </div>

        <template v-else>
          <section v-if="overview.metrics.length" class="metric-grid">
            <article v-for="metric in overview.metrics" :key="metric.id" class="card metric-card">
              <div class="metric-label">{{ metric.label }}</div>
              <p v-if="metric.error" class="metric-error">{{ metric.error }}</p>
              <template v-else-if="metric.display === 'progress'">
                <div class="metric-value">{{ formatNumber(metric.value) }}<span class="metric-unit"> / {{ formatNumber(metric.total) }}</span></div>
                <div class="progress" role="progressbar" :aria-valuenow="percent(metric)" aria-valuemin="0" aria-valuemax="100" :aria-label="metric.label">
                  <div class="progress-fill" :style="{ width: percent(metric) + '%' }"></div>
                </div>
                <div class="metric-sub">{{ percent(metric) }}%</div>
              </template>
              <div v-else class="metric-value">{{ formatNumber(metric.value) }}</div>
            </article>
          </section>

          <section v-if="overview.trend" class="card block">
            <div class="card-header"><span class="card-title">{{ overview.trend.label }}</span></div>
            <p v-if="overview.trend.error" class="metric-error">{{ overview.trend.error }}</p>
            <p v-else-if="!trendPoints.length" class="hint">暂无数据</p>
            <div v-else class="trend">
              <div v-for="point in trendPoints" :key="point.key" class="trend-col" :title="`${point.label}：${formatNumber(point.value)}`">
                <span class="trend-value">{{ formatNumber(point.value) }}</span>
                <span class="trend-bar" :style="{ height: point.height + '%' }"></span>
                <span class="trend-label">{{ point.label }}</span>
              </div>
            </div>
          </section>

          <section v-if="overview.runs" class="card block">
            <div class="card-header"><span class="card-title">{{ overview.runs.label }}</span></div>
            <p v-if="overview.runs.error" class="metric-error">{{ overview.runs.error }}</p>
            <p v-else-if="!overview.runs.rows.length" class="hint">暂无记录</p>
            <div v-else class="table-wrap">
              <table class="runs-table">
                <thead>
                  <tr>
                    <th v-for="column in overview.runs.columns" :key="column" scope="col">{{ column }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, index) in overview.runs.rows" :key="index">
                    <td v-for="column in overview.runs.columns" :key="column">{{ formatCell(row[column]) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </template>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '../components/PageHeader.vue'
import { pluginApi } from '../api'

const route = useRoute()
const router = useRouter()
const setPageTabTitle = inject('setPageTabTitle', () => {})

const kindLabels = { crawler: '爬虫', dashboard: '看板', service: '服务' }

const plugins = ref([])
const listLoading = ref(false)
const listError = ref('')
const overview = ref(null)
const loading = ref(false)
const error = ref('')
const tab = ref('data')

const slug = computed(() => route.params.slug || '')

const formatNumber = value => {
  if (value === null || value === undefined) return '—'
  return typeof value === 'number' ? value.toLocaleString('zh-CN') : String(value)
}

const formatTime = value => {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

const formatCell = value => {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'object') {
    return Object.entries(value).map(([key, item]) => `${key} ${item}`).join(' · ') || '—'
  }
  if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(value)) return formatTime(value)
  return String(value)
}

const percent = metric => {
  const total = Number(metric.total)
  const value = Number(metric.value)
  if (!total || Number.isNaN(value)) return 0
  return Math.max(0, Math.min(100, Math.round((value / total) * 100)))
}

const trendPoints = computed(() => {
  const points = overview.value?.trend?.points || []
  const max = points.reduce((peak, point) => Math.max(peak, Number(point.y) || 0), 0)
  return [...points].reverse().map(point => {
    const raw = point.x
    const date = new Date(raw)
    const label = Number.isNaN(date.getTime())
      ? String(raw)
      : `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
    const value = Number(point.y) || 0
    return { key: String(raw), label, value, height: max ? Math.round((value / max) * 100) : 0 }
  })
})

const open = target => router.push(`/plugins/${target}`)
const goList = () => router.push('/plugins')

const loadList = async () => {
  listLoading.value = true
  listError.value = ''
  try {
    const { data } = await pluginApi.list()
    plugins.value = data
  } catch (e) {
    listError.value = e.response?.data?.detail || '加载插件失败'
  } finally {
    listLoading.value = false
  }
}

const loadOverview = async () => {
  loading.value = true
  error.value = ''
  try {
    const { data } = await pluginApi.overview(slug.value)
    overview.value = data
    tab.value = 'data'
    if (data.plugin?.name) setPageTabTitle(data.plugin.name)
  } catch (e) {
    overview.value = null
    error.value = e.response?.data?.detail || '加载插件进展失败'
  } finally {
    loading.value = false
  }
}

watch(slug, value => {
  overview.value = null
  error.value = ''
  if (value) loadOverview()
  else loadList()
}, { immediate: true })
</script>

<style scoped>
.plugins-page { display: flex; flex-direction: column; gap: var(--space-4); }
.hint { color: var(--text3); font-size: 14px; margin: 0; }
.error { color: var(--danger); font-size: 14px; margin: 0; display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.meta { color: var(--text3); font-size: 12px; margin: 0; }

.plugin-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: var(--space-4); }
.plugin-card { display: flex; flex-direction: column; gap: var(--space-3); }
.plugin-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.plugin-head h3 { font-size: 16px; font-weight: 600; color: var(--text); margin: 0; }
.plugin-desc { color: var(--text2); font-size: 14px; margin: 0; }
.plugin-foot { display: flex; justify-content: flex-start; margin-top: auto; }

.plugin-title { display: flex; flex-direction: column; gap: var(--space-2); }
.plugin-title h2 { font-size: 20px; font-weight: 600; color: var(--text); margin: 0; }

.metric-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: var(--space-4); }
.metric-card { display: flex; flex-direction: column; gap: var(--space-2); }
.metric-label { font-size: 13px; color: var(--text2); }
.metric-value { font-size: 24px; font-weight: 600; color: var(--text); }
.metric-unit { font-size: 13px; font-weight: 400; color: var(--text3); }
.metric-sub { font-size: 12px; color: var(--text3); }
.metric-error { color: var(--danger); font-size: 13px; margin: 0; }
.progress { height: 8px; border-radius: var(--radius-sm); background: var(--surface2); overflow: hidden; }
.progress-fill { height: 100%; background: var(--primary); transition: width var(--transition); }

.block { display: flex; flex-direction: column; gap: var(--space-3); }
.trend { display: flex; align-items: flex-end; gap: var(--space-3); height: 180px; overflow-x: auto; }
.trend-col { display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 4px; min-width: 56px; height: 100%; }
.trend-bar { width: 28px; min-height: 2px; border-radius: var(--radius-sm) var(--radius-sm) 0 0; background: var(--primary); }
.trend-value { font-size: 12px; color: var(--text2); }
.trend-label { font-size: 12px; color: var(--text3); }

.table-wrap { overflow-x: auto; }
.runs-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.runs-table th, .runs-table td { padding: 8px 12px; text-align: left; border-bottom: 1px solid var(--divider); white-space: nowrap; }
.runs-table td { color: var(--text); }

.embed-wrap { border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; background: var(--surface); }
.embed-frame { display: block; width: 100%; height: 70vh; border: 0; }
</style>
