<template>
  <div class="automation-page">
    <PageHeader>
      <button class="btn btn-primary" @click="openCreate">新建自动化</button>
    </PageHeader>
    <p class="page-hint">到点自动创建并派发工作给人；工作会出现在负责人的「工作」列表。派发给 Agent 并自动执行尚未开放。</p>
    <p v-if="error" class="error" role="alert">{{ error }} <button class="btn btn-ghost btn-sm" @click="load">重试</button></p>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>

    <div class="filters">
      <input v-model="search" placeholder="搜索自动化名称" aria-label="搜索自动化名称" @keyup.enter="load" />
      <SearchSelect v-model="enabledFilter" :options="enabledOptions" placeholder="全部状态" aria-label="状态筛选" @change="load" />
    </div>

    <p v-if="loading">正在加载自动化…</p>
    <template v-else>
      <article v-for="row in rows" :key="row.id" class="panel auto-row">
        <div class="auto-main">
          <div class="auto-heading">
            <h3>{{ row.name }}</h3>
            <span class="pill" :class="row.enabled ? 'on' : 'off'">{{ row.enabled ? '运行中' : '已停用' }}</span>
            <span v-if="row.last_status" class="pill" :class="row.last_status">{{ statusLabels[row.last_status] || row.last_status }}</span>
          </div>
          <p class="meta">{{ scheduleText(row) }} · {{ row.timezone === 'Asia/Shanghai' ? '北京时间' : row.timezone }}</p>
          <p class="meta">派发工作：<strong>{{ row.work_template.title }}</strong> → {{ targetText(row) }}<template v-if="row.work_template.project_id"> · {{ projectName(row.work_template.project_id) }}</template></p>
          <p class="meta">下次运行：{{ row.enabled ? format(row.next_run_at) : '停用中' }}<template v-if="row.last_run_at"> · 最近运行：{{ format(row.last_run_at) }}</template></p>
          <p v-if="row.last_error" :class="row.last_status === 'success' ? 'meta' : 'error'">{{ row.last_status === 'success' ? '运行提示' : '最近错误' }}：{{ row.last_error }}</p>
        </div>
        <div class="auto-actions">
          <button class="btn btn-ghost btn-sm" :disabled="busy === row.id" @click="runNow(row)">{{ busy === row.id ? '运行中…' : '立即运行' }}</button>
          <button class="btn btn-ghost btn-sm" @click="openEdit(row)">编辑</button>
          <button class="btn btn-ghost btn-sm" :disabled="busy === row.id" @click="toggle(row)">{{ row.enabled ? '停用' : '启用' }}</button>
          <button class="btn btn-ghost btn-sm" @click="openRuns(row)">运行记录</button>
          <button class="btn btn-danger btn-sm" :disabled="busy === row.id" @click="remove(row)">删除</button>
        </div>
      </article>
      <p v-if="!rows.length" class="empty">还没有自动化规则。新建后，系统会按你设置的时间自动创建并派发工作。</p>
    </template>

    <Transition name="modal">
    <div v-if="editing" class="overlay" @click.self="editing = null">
      <form class="panel editor" role="dialog" aria-modal="true" aria-label="编辑自动化" @submit.prevent="save">
        <header class="editor-head"><h3>{{ editing.id ? '编辑自动化' : '新建自动化' }}</h3><button type="button" class="btn btn-ghost btn-sm" @click="editing = null">关闭</button></header>

        <label>规则名称 <input v-model="form.name" required maxlength="120" placeholder="例如：每日销售日报派发" /></label>

        <fieldset>
          <legend>执行时间</legend>
          <div class="grid-3">
            <label>频率
              <SearchSelect v-model="form.kind" :options="kindOptions" aria-label="执行频率" @change="onKindChange" />
            </label>
            <label>时区 <input :value="timezoneLabel" disabled aria-label="时区" /></label>
            <label v-if="form.kind === 'interval'">间隔
              <span class="inline"><input v-model.number="form.interval_value" type="number" :min="form.interval_unit === 'minute' ? 5 : 1" :max="form.interval_unit === 'day' ? 7 : form.interval_unit === 'hour' ? 168 : 10080" required /> <SearchSelect v-model="form.interval_unit" :options="intervalUnits" aria-label="间隔单位" /></span>
            </label>
            <label v-else>时间 <input v-model="form.time" type="time" required aria-label="执行时间" /></label>
          </div>
          <div v-if="form.kind === 'weekly'" class="weekdays" role="group" aria-label="执行星期">
            <label v-for="day in weekdayOptions" :key="day.value" class="check">
              <input v-model="form.weekdays" type="checkbox" :value="day.value" />{{ day.label }}
            </label>
          </div>
          <label v-if="form.kind === 'monthly'" class="month-day">每月日期 <input v-model.number="form.day_of_month" type="number" min="1" max="28" required aria-label="每月日期" /> 日（为避免短月歧义，仅支持 1–28 日）</label>
          <p class="hint">按分钟扫描触发，实际执行误差通常在 30 秒内；服务重启错过窗口超过 30 分钟时记为「跳过」，不会补发一整批。</p>
        </fieldset>

        <fieldset>
          <legend>派发的工作</legend>
          <p class="hint">标题、目标等字段支持占位符 {date}、{datetime}、{weekday}，运行时替换为规则时区的日期。</p>
          <label>标题 <input v-model="form.title" required maxlength="200" placeholder="例如：每日销售日报 {date}" /></label>
          <label>执行目标 <textarea v-model="form.goal" required maxlength="2000" rows="3" placeholder="写清业务口径、边界和要达成的结果" /></label>
          <label>交付要求 <textarea v-model="form.deliverable_requirement" maxlength="2000" rows="2" placeholder="需要提交什么结果，如何验收" /></label>
          <label>补充说明 <textarea v-model="form.description" maxlength="4000" rows="2" placeholder="背景或补充口径（可选）" /></label>
          <div class="grid-3">
            <label>派发方式
              <span class="segmented" role="group" aria-label="派发方式">
                <button type="button" :class="{ active: form.target_mode === 'user' }" @click="form.target_mode = 'user'">指定成员</button>
                <button type="button" :class="{ active: form.target_mode === 'departments' }" @click="form.target_mode = 'departments'">按部门（含下级）</button>
              </span>
            </label>
            <label>验收人 <SearchSelect v-model="form.reviewer_choice" :options="reviewerOptions" placeholder="选择验收人" aria-label="验收人" /><small v-if="form.reviewer_choice === SUPERVISOR" class="reviewer-hint">按负责人所属部门负责人验收；无上级时本人验收。</small></label>
            <label>所属项目 <SearchSelect v-model="form.project_id" :options="projectOptions" placeholder="不属于项目" aria-label="所属项目" /></label>
            <label>优先级 <SearchSelect v-model="form.priority" :options="priorityOptions" aria-label="优先级" /></label>
            <label>截止时间
              <span class="inline"><input v-model.number="form.due_value" type="number" min="0" max="720" placeholder="0" /> <SearchSelect v-model="form.due_unit" :options="dueUnits" aria-label="截止时间单位" /></span>
            </label>
          </div>
          <label v-if="form.target_mode === 'user'">负责人 <SearchSelect v-model="form.assignee_id" :options="memberOptions" placeholder="选择空间成员" aria-label="负责人" /></label>
          <div v-else class="dept-field">
            <span class="field-label">派发部门</span>
            <DepartmentPicker v-model="form.unit_ids" :units="units" :members="orgMembers" />
            <p class="hint">当前将派发 {{ targetPreview.length }} 名有效成员；执行时按当时的部门成员重新展开，已离开空间的人会被跳过。</p>
          </div>
          <p class="hint">截止时间留空或 0 表示不设置；相对触发时间计算。</p>
        </fieldset>

        <label class="check"><input v-model="form.enabled" type="checkbox" /> 保存后立即启用</label>
        <p v-if="editorError" class="error" role="alert">{{ editorError }}</p>
        <footer class="editor-actions">
          <button type="button" class="btn btn-ghost" @click="editing = null">取消</button>
          <button type="submit" class="btn btn-primary" :disabled="saving || !form.title.trim() || !form.goal.trim() || targetMissing">{{ saving ? '保存中…' : '保存' }}</button>
        </footer>
      </form>
    </div>
    </Transition>

    <Transition name="modal">
    <div v-if="runsFor" class="overlay" @click.self="runsFor = null">
      <section class="panel runs" role="dialog" aria-modal="true" aria-label="运行记录">
        <header class="editor-head"><h3>运行记录 · {{ runsFor.name }}</h3><button type="button" class="btn btn-ghost btn-sm" @click="runsFor = null">关闭</button></header>
        <p v-if="runsLoading">正在加载…</p>
        <table v-else-if="runGroups.length">
          <thead><tr><th>计划时间</th><th>触发</th><th>结果</th></tr></thead>
          <tbody>
            <tr v-for="group in runGroups" :key="group.key">
              <td>{{ format(group.scheduled_for) }}</td>
              <td>{{ group.trigger_kind === 'manual' ? '手动' : '定时' }}</td>
              <td>
                <template v-if="group.success.length">
                  <span class="pill success">已派发 {{ group.success.length }} 个工作</span>
                  <router-link v-for="run in group.success" :key="run.id" :to="`/works/${run.work_id}`" @click="runsFor = null">查看</router-link>
                </template>
                <span v-else-if="group.failed.length" class="error">{{ group.failed[0].error || '运行失败' }}</span>
                <span v-if="group.skipped.length" class="meta skip-note">跳过 {{ group.skipped.length }} 个：{{ group.skipped.map(run => run.error).join('；') }}</span>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else class="empty">还没有运行记录。</p>
      </section>
    </div>
    </Transition>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import api, { automationApi } from '../api'
import { auth } from '../auth'
import PageHeader from '../components/PageHeader.vue'
import SearchSelect from '../components/SearchSelect.vue'
import DepartmentPicker from '../components/DepartmentPicker.vue'
import { membersInUnits, unitPath } from '../utils/orgUnits'

const rows = ref([]), orgMembers = ref([]), units = ref([]), projects = ref([])
const loading = ref(false), saving = ref(false), busy = ref('')
const error = ref(''), notice = ref('')
const search = ref(''), enabledFilter = ref('')
const editing = ref(null), editorError = ref('')
const runsFor = ref(null), runRows = ref([]), runsLoading = ref(false)

const kindOptions = [
  { value: 'daily', label: '每天' },
  { value: 'weekly', label: '每周' },
  { value: 'monthly', label: '每月' },
  { value: 'interval', label: '按间隔' },
]
const weekdayOptions = [
  { value: 1, label: '周一' }, { value: 2, label: '周二' }, { value: 3, label: '周三' },
  { value: 4, label: '周四' }, { value: 5, label: '周五' }, { value: 6, label: '周六' }, { value: 7, label: '周日' },
]
const intervalUnits = [
  { value: 'minute', label: '分钟' }, { value: 'hour', label: '小时' }, { value: 'day', label: '天' },
]
const dueUnits = [
  { value: 'none', label: '不设截止' }, { value: 'hour', label: '小时后' }, { value: 'day', label: '天后' }, { value: 'minute', label: '分钟后' },
]
const priorityOptions = [
  { value: 'P0', label: 'P0 · 紧急' }, { value: 'P1', label: 'P1 · 高' },
  { value: 'P2', label: 'P2 · 普通' }, { value: 'P3', label: 'P3 · 低' },
]
const enabledOptions = [
  { value: '', label: '全部状态' }, { value: 'true', label: '运行中' }, { value: 'false', label: '已停用' },
]
const statusLabels = { success: '成功', failed: '失败', skipped: '已跳过', paused: '已暂停' }
const timezone = 'Asia/Shanghai'
const timezoneLabel = '北京时间（Asia/Shanghai）'

const memberOptions = computed(() => orgMembers.value.map(m => ({ value: m.user_id, label: m.display_name })))
const SUPERVISOR = '__supervisor__'
const reviewerOptions = computed(() => [
  { value: SUPERVISOR, label: '上级（部门负责人）' },
  { value: '', label: '规则创建人' },
  ...memberOptions.value,
])
const projectOptions = computed(() => [{ value: '', label: '不属于项目' }, ...projects.value.filter(p => p.status !== 'archived').map(p => ({ value: p.id, label: p.title }))])
const memberNames = computed(() => Object.fromEntries(orgMembers.value.map(m => [m.user_id, m.display_name])))
const projectNames = computed(() => Object.fromEntries(projects.value.map(p => [p.id, p.title])))
const targetPreview = computed(() => form.target_mode === 'departments' ? membersInUnits(form.unit_ids, units.value, orgMembers.value) : [])
const targetMissing = computed(() => form.target_mode === 'user' ? !form.assignee_id : !targetPreview.value.length)
const runGroups = computed(() => {
  const groups = new Map()
  for (const run of runRows.value) {
    const key = `${run.scheduled_for}|${run.trigger_kind}`
    if (!groups.has(key)) {
      groups.set(key, { key, scheduled_for: run.scheduled_for, trigger_kind: run.trigger_kind, success: [], failed: [], skipped: [] })
    }
    const group = groups.get(key)
    if (run.status === 'success') group.success.push(run)
    else if (run.status === 'skipped') group.skipped.push(run)
    else group.failed.push(run)
  }
  return [...groups.values()].sort((a, b) => new Date(b.scheduled_for) - new Date(a.scheduled_for))
})

const form = reactive(blankForm())

function blankForm() {
  return {
    name: '', enabled: true, kind: 'daily', time: '09:00', weekdays: [1],
    day_of_month: 1, interval_value: 1, interval_unit: 'day',
    title: '', goal: '', description: '', deliverable_requirement: '',
    target_mode: 'user', assignee_id: '', unit_ids: [], reviewer_choice: SUPERVISOR, project_id: '', priority: 'P2',
    due_value: null, due_unit: 'none',
  }
}

function detail(e) {
  const data = e?.response?.data?.detail
  if (typeof data === 'string') return data
  if (Array.isArray(data)) return data.map(item => item.msg || item).join('；')
  return e?.message || '操作失败'
}
function format(value) {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}
function nameOf(id) { return memberNames.value[id] || '已停用成员' }
function projectName(id) { return projectNames.value[id] || '已归档项目' }
function targetText(row) {
  const template = row.work_template || {}
  if (template.unit_ids?.length) {
    const names = template.unit_ids.map(id => unitPath(id, units.value) || '已删除部门')
    const count = membersInUnits(template.unit_ids, units.value, orgMembers.value).length
    return `按部门：${names.join('、')}（当前 ${count} 人）`
  }
  return nameOf(template.assignee_id)
}
function scheduleText(row) {
  const clock = row.schedule_time || ''
  if (row.schedule_kind === 'daily') return `每天 ${clock}`
  if (row.schedule_kind === 'weekly') {
    const days = (row.weekdays || []).map(day => weekdayOptions.find(o => o.value === day)?.label || day).join('、')
    return `每${days || '周'} ${clock}`
  }
  if (row.schedule_kind === 'monthly') return `每月 ${row.day_of_month} 日 ${clock}`
  const minutes = row.interval_minutes || 0
  if (minutes % 1440 === 0) return `每 ${minutes / 1440} 天`
  if (minutes % 60 === 0) return `每 ${minutes / 60} 小时`
  return `每 ${minutes} 分钟`
}

async function load() {
  loading.value = true; error.value = ''
  try {
    const { data } = await automationApi.list({
      search: search.value,
      enabled: enabledFilter.value,
    })
    rows.value = data
  } catch (e) { error.value = detail(e) } finally { loading.value = false }
}

async function loadOptions() {
  const [unitResult, memberResult, projectResult] = await Promise.allSettled([
    api.get('/organization/units'),
    api.get('/organization/members'),
    api.get('/projects'),
  ])
  if (unitResult.status === 'fulfilled') units.value = unitResult.value.data
  if (memberResult.status === 'fulfilled') orgMembers.value = memberResult.value.data
  else error.value = '无法加载空间成员'
  if (projectResult.status === 'fulfilled') projects.value = projectResult.value.data
}

function onKindChange() {
  if (form.kind === 'weekly' && !form.weekdays.length) form.weekdays = [1]
}

function openCreate() {
  Object.assign(form, blankForm())
  form.assignee_id = auth.user?.id || ''
  editorError.value = ''
  editing.value = { id: null }
}

function openEdit(row) {
  const t = row.work_template || {}
  const minutes = t.due_offset_minutes || 0
  const departments = Array.isArray(t.unit_ids) && t.unit_ids.length > 0
  Object.assign(form, blankForm(), {
    name: row.name, enabled: row.enabled,
    kind: row.schedule_kind, time: row.schedule_time || '09:00',
    weekdays: row.weekdays?.length ? [...row.weekdays] : [1],
    day_of_month: row.day_of_month || 1,
    title: t.title || '', goal: t.goal || '', description: t.description || '',
    deliverable_requirement: t.deliverable_requirement || '',
    target_mode: departments ? 'departments' : 'user',
    assignee_id: departments ? '' : (t.assignee_id || ''),
    unit_ids: departments ? [...t.unit_ids] : [],
    reviewer_choice: t.reviewer_mode === 'supervisor' ? SUPERVISOR : (t.reviewer_id || ''),
    project_id: t.project_id || '', priority: t.priority || 'P2',
  })
  if (row.schedule_kind === 'interval') {
    const m = row.interval_minutes || 60
    if (m % 1440 === 0) { form.interval_value = m / 1440; form.interval_unit = 'day' }
    else if (m % 60 === 0) { form.interval_value = m / 60; form.interval_unit = 'hour' }
    else { form.interval_value = m; form.interval_unit = 'minute' }
  }
  if (minutes) {
    if (minutes % 1440 === 0) { form.due_value = minutes / 1440; form.due_unit = 'day' }
    else if (minutes % 60 === 0) { form.due_value = minutes / 60; form.due_unit = 'hour' }
    else { form.due_value = minutes; form.due_unit = 'minute' }
  } else { form.due_value = null; form.due_unit = 'none' }
  editorError.value = ''
  editing.value = row
}

function intervalMinutes() {
  const factor = { minute: 1, hour: 60, day: 1440 }[form.interval_unit] || 1
  return Math.max(5, Math.round((Number(form.interval_value) || 0) * factor))
}
function dueMinutes() {
  if (form.due_unit === 'none' || !form.due_value) return null
  const factor = { hour: 60, day: 1440, minute: 1 }[form.due_unit] || 60
  return Math.min(43200, Math.round(Number(form.due_value) * factor))
}
function payload(enabled) {
  return {
    name: form.name.trim(),
    enabled,
    schedule_kind: form.kind,
    schedule_time: form.kind === 'interval' ? null : form.time,
    weekdays: form.kind === 'weekly' ? [...form.weekdays] : [],
    day_of_month: form.kind === 'monthly' ? Number(form.day_of_month) : null,
    interval_minutes: form.kind === 'interval' ? intervalMinutes() : null,
    timezone,
    work_template: {
      title: form.title.trim(), goal: form.goal.trim(),
      description: form.description || '', deliverable_requirement: form.deliverable_requirement || '',
      assignee_id: form.target_mode === 'user' ? (form.assignee_id || null) : null,
      unit_ids: form.target_mode === 'departments' ? [...form.unit_ids] : [],
      reviewer_mode: form.reviewer_choice === SUPERVISOR ? 'supervisor' : 'user',
      reviewer_id: form.reviewer_choice === SUPERVISOR ? null : (form.reviewer_choice || null),
      project_id: form.project_id || null, priority: form.priority,
      due_offset_minutes: dueMinutes(),
    },
  }
}

async function save() {
  saving.value = true; editorError.value = ''
  try {
    if (editing.value.id) await automationApi.update(editing.value.id, payload(form.enabled))
    else await automationApi.create(payload(form.enabled))
    editing.value = null
    notice.value = form.enabled ? '自动化已保存，将按设置时间运行' : '自动化已保存（未启用）'
    await load()
  } catch (e) { editorError.value = detail(e) } finally { saving.value = false }
}

async function toggle(row) {
  busy.value = row.id
  try {
    await automationApi.update(row.id, payloadFrom(row, !row.enabled))
    await load()
  } catch (e) { error.value = detail(e) } finally { busy.value = '' }
}
function payloadFrom(row, enabled) {
  return {
    name: row.name, enabled,
    schedule_kind: row.schedule_kind, schedule_time: row.schedule_time,
    weekdays: row.weekdays || [], day_of_month: row.day_of_month,
    interval_minutes: row.interval_minutes, timezone: row.timezone,
    work_template: row.work_template,
  }
}

async function runNow(row) {
  busy.value = row.id; error.value = ''; notice.value = ''
  try {
    const { data } = await automationApi.run(row.id)
    if (data.status === 'success') {
      const count = data.work_ids?.length || 0
      const skipped = data.skipped?.length || 0
      notice.value = `已派发 ${count} 个工作${skipped ? `，跳过 ${skipped} 个无效对象` : ''}，可到「工作」页查看`
    } else notice.value = data.error || '运行失败'
    await load()
  } catch (e) { error.value = detail(e) } finally { busy.value = '' }
}

async function openRuns(row) {
  runsFor.value = row; runsLoading.value = true; runRows.value = []
  try { runRows.value = (await automationApi.runs(row.id)).data }
  catch (e) { error.value = detail(e) }
  finally { runsLoading.value = false }
}

async function remove(row) {
  if (!confirm(`删除自动化「${row.name}」？已派发的工作不受影响。`)) return
  busy.value = row.id
  try { await automationApi.remove(row.id); await load() }
  catch (e) { error.value = detail(e) }
  finally { busy.value = '' }
}

let timer
onMounted(async () => {
  await Promise.all([load(), loadOptions()])
  timer = setInterval(load, 60000)
})
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.automation-page { font-size: 13px; color: var(--text); }
.page-hint { color: var(--text2); margin: 0 0 14px; line-height: 1.7; }
.panel { padding: 18px 20px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface-card); margin-bottom: 14px; }
.filters { display: flex; flex-wrap: wrap; gap: 10px; margin: 12px 0; }
.filters input { flex: 1; min-width: 220px; padding: 9px 12px; border: 1px solid var(--border); border-radius: 8px; color: var(--text); background: var(--surface); font: inherit; }
.auto-row { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 14px; }
.auto-main { flex: 1; min-width: 260px; }
.auto-heading { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.auto-heading h3 { margin: 0; font-size: 16px; }
.meta { margin: 7px 0 0; color: var(--text2); overflow-wrap: anywhere; }
.auto-actions { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 8px; }
.pill { display: inline-flex; align-items: center; padding: 2px 9px; border-radius: 999px; font-size: 12px; border: 1px solid var(--border); color: var(--text2); }
.pill.on, .pill.success { color: var(--success, var(--primary)); border-color: color-mix(in srgb, var(--success, var(--primary)) 40%, var(--border)); }
.pill.failed, .pill.paused { color: var(--danger); border-color: color-mix(in srgb, var(--danger) 40%, var(--border)); }
.pill.skipped { color: var(--text2); }
.pill.off { color: var(--text3); }
.error { color: var(--danger); }
.notice { color: var(--primary); }
.empty { text-align: center; color: var(--text2); padding: 36px 0; }
.overlay { position: fixed; inset: 0; z-index: 1000; background: var(--overlay); backdrop-filter: var(--glass-reading-backdrop, blur(8px)); display: grid; place-items: center; padding: 20px; }
.editor { width: min(760px, 100%); max-height: 88dvh; overflow: auto; box-sizing: border-box; background: var(--surface-dialog); box-shadow: var(--shadow-dialog); margin: 0; }
.editor-head { display: flex; align-items: center; justify-content: space-between; }
.editor-head h3 { margin: 0; font-size: 17px; }
.editor label { display: grid; gap: 6px; margin: 12px 0; color: var(--text2); }
.editor input, .editor textarea { box-sizing: border-box; width: 100%; padding: 9px 11px; border: 1px solid var(--border); border-radius: 8px; color: var(--text); background: var(--surface); font: inherit; }
.editor input:disabled { opacity: .7; }
.editor fieldset { border: 1px solid var(--border); border-radius: 10px; padding: 6px 14px 12px; margin: 14px 0; }
.editor legend { padding: 0 6px; color: var(--text); font-weight: 500; }
.grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 0 14px; }
.inline { display: flex; gap: 8px; align-items: center; }
.inline input { flex: 1; }
.weekdays { display: flex; flex-wrap: wrap; gap: 12px; margin: 6px 0 10px; }
.check { display: inline-flex; align-items: center; gap: 6px; color: var(--text); }
.check input { width: auto; }
.month-day input { width: 88px; }
.segmented { display: inline-flex; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
.segmented button { padding: 8px 12px; border: 0; background: var(--surface); color: var(--text2); font: inherit; cursor: pointer; }
.segmented button + button { border-left: 1px solid var(--border); }
.segmented button.active { background: var(--primary); color: var(--primary-text); }
.reviewer-hint { display: block; margin-top: 2px; color: var(--text2); font-size: 12px; line-height: 18px; }
.dept-field { display: grid; gap: 6px; margin: 10px 0; }
.field-label { color: var(--text2); }
.skip-note { display: block; margin-top: 4px; }
.hint { color: var(--text2); font-size: 12px; line-height: 1.7; margin: 6px 0; }
.editor-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 8px; }
.runs { width: min(680px, 100%); max-height: 80dvh; overflow: auto; background: var(--surface-dialog); box-shadow: var(--shadow-dialog); margin: 0; }
.runs table { width: 100%; border-collapse: collapse; margin-top: 10px; }
.runs th, .runs td { text-align: left; padding: 9px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
.runs th { color: var(--text2); font-weight: 500; }
.runs a { color: var(--primary); }
</style>