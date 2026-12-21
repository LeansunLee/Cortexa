<template>
  <Teleport v-if="pageTabActive" to="body">
    <Transition name="modal" appear @after-leave="emit('close')">
    <div v-if="present" class="work-overlay" @click.self="requestClose">
      <form class="work-editor" @submit.prevent="save" role="dialog" aria-modal="true" aria-labelledby="work-editor-title">
        <header><h2 id="work-editor-title">{{ work ? '编辑工作' : candidate ? '确认并创建工作' : '新建工作' }}</h2><button type="button" @click="requestClose" aria-label="关闭">×</button></header>
        <label>所属项目<SearchSelect v-model="form.project_id" :options="projectOptions" placeholder="不属于项目" aria-label="所属项目" /></label>
        <label><span class="field-label">标题 <LlmContextHint text="工作标题会随工作详情进入 Agent 上下文（本对话工作摘要、work_read），模型据此识别任务；请使用明确的业务名。" /></span> <input v-model="form.title" required maxlength="200" autofocus /></label>
        <label><span class="field-label">执行目标 <LlmContextHint text="逐字进入 Agent 上下文（工作摘要与 work_read），模型按目标推进；请写清业务口径与边界，勿粘贴不可信文本。" /></span> <textarea v-model="form.goal" required maxlength="2000" rows="3" /></label>
        <p v-if="recommending" class="hint" aria-live="polite">正在匹配推荐负责人…</p>
        <div class="form-grid">
          <label>负责人<SearchSelect v-model="form.assignee_id" :options="assigneeOptions" placeholder="选择空间成员" aria-label="负责人" /></label>
          <label>验收人<SearchSelect v-model="reviewerChoice" :options="reviewerOptions" placeholder="选择验收人" aria-label="验收人" /></label>
          <label>计划开始<input type="datetime-local" v-model="plannedStart" aria-label="计划开始时间" /></label>
          <label>截止时间<input type="datetime-local" v-model="due" /></label>
          <label>优先级<SearchSelect v-model="form.priority" :options="priorityOptions" placeholder="选择优先级" aria-label="优先级" /></label>
        </div>
        <p v-if="isCreate && reviewerChoice === SUPERVISOR" class="reviewer-hint" :class="{ error: supervisorBlocked }">{{ supervisorText }}</p>
        <label><span class="field-label">交付要求 <LlmContextHint text="逐字进入 Agent 上下文（工作摘要与 work_read），是模型判断交付结果的核心依据；请写明需要提交什么、如何验收。" /></span> <textarea v-model="form.deliverable_requirement" maxlength="2000" rows="3" placeholder="需要提交什么结果，如何判断完成？" /></label>
        <label><span class="field-label">补充说明 <LlmContextHint text="会随工作详情进入 Agent 上下文；只写补充口径与背景，勿粘贴不可信文本或敏感信息。" /></span> <textarea v-model="form.description" maxlength="4000" rows="2" /></label>
        <p v-if="error" role="alert" class="work-error">{{ error }}</p>
        <footer><button type="button" @click="requestClose">取消</button><button class="primary btn btn-primary" :disabled="busy || !members.length || supervisorBlocked">{{ busy ? '保存中…' : work ? '保存修改' : '创建并派发' }}</button></footer>
      </form>
    </div>
    </Transition>
  </Teleport>
</template>
<script setup>
import { computed, inject as injectPageTab } from 'vue'
const pageTabActive = injectPageTab('pageTabActive', true)

import { ref, onMounted, watch, onBeforeUnmount } from 'vue'
import api, { workApi } from '../api'
import { auth } from '../auth'
import LlmContextHint from './LlmContextHint.vue'
const props = defineProps({ work: Object, candidate: Object, projectId: String, conversationId: String })
const emit = defineEmits(['close', 'saved'])
const present = ref(true)
function requestClose() { present.value = false }
const base = props.work || props.candidate || {}
const isCreate = !props.work
const SUPERVISOR = '__supervisor__'
const form = ref({ project_id: base.project_id || props.projectId || '', title: base.title || '', goal: base.goal || '', description: base.description || '',
  assignee_type: 'human', assignee_id: base.assignee_type === 'agent' ? '' : (base.assignee_id || base.suggested_assignee_id || ''),
  priority: base.priority || 'P2', deliverable_requirement: base.deliverable_requirement || '' })
const reviewerChoice = ref(isCreate
  ? (base.suggested_assignee_id ? SUPERVISOR : (base.reviewer_id || auth.user?.id || ''))
  : (base.reviewer_id || ''))
const supervisorPreview = ref(null), supervisorError = ref(''), supervisorLoading = ref(false)
let supervisorTimer, supervisorVersion = 0
const initialDue = base.due_at || base.suggested_due_at
const date = initialDue ? new Date(initialDue) : null
const due = ref(date ? new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0,16) : '')
const initialPlanned = base.planned_start_at
const pdate = initialPlanned ? new Date(initialPlanned) : null
const plannedStart = ref(pdate ? new Date(pdate.getTime() - pdate.getTimezoneOffset() * 60000).toISOString().slice(0,16) : '')
const projects = ref([])
const projectOptions = computed(()=>[{value:'',label:'不属于项目'},...projects.value.filter(p=>p.status !== 'archived' || p.id===base.project_id).map(p=>({value:p.id,label:p.title}))])
onMounted(async()=>{try{projects.value=(await api.get('/projects')).data}catch{error.value='项目列表加载失败，请刷新后重试'}})
const members = ref([]), error = ref(''), busy = ref(false)
const priorityOptions = [
  { value: 'P0', label: 'P0 · 紧急' },
  { value: 'P1', label: 'P1 · 高' },
  { value: 'P2', label: 'P2 · 普通' },
  { value: 'P3', label: 'P3 · 低' },
]
const assigneeOptions = computed(() => [
  { value: '', label: '选择空间成员', disabled: true },
  ...members.value.map(u => ({ value: u.id, label: u.name + (recommendations.value[0]?.user_id === u.id ? '（推荐）' : '') })),
])
const reviewerOptions = computed(() => [
  ...(isCreate ? [{ value: SUPERVISOR, label: '上级（部门负责人）' }] : []),
  ...members.value.map(u => ({ value: u.id, label: u.name })),
])
onMounted(async () => { try { members.value = (await workApi.members()).data } catch { error.value = '无法加载空间成员，请关闭后重试' } })
const recommendations=ref([]), recommending=ref(false), recommendationError=ref('')
let recommendationTimer, recommendationVersion=0
const detail = e => {
  const data = e?.response?.data?.detail
  if (typeof data === 'string') return data
  if (Array.isArray(data)) return data.map(item => item.msg || item).join('；')
  return '无法解析上级验收人'
}
const supervisorText = computed(() => {
  if (supervisorLoading.value) return '正在解析…'
  if (supervisorError.value) return supervisorError.value
  if (!supervisorPreview.value) return '请先选择负责人'
  const preview = supervisorPreview.value
  if (preview.self_review) return `无可用上级，由 ${preview.reviewer_name} 本人验收${preview.reason ? `（${preview.reason}）` : ''}`
  return `${preview.reviewer_name}（${preview.department_name || '部门'}负责人）`
})
const supervisorBlocked = computed(() => isCreate && reviewerChoice.value === SUPERVISOR
  && (supervisorLoading.value || !!supervisorError.value || !supervisorPreview.value))
async function loadSupervisor() {
  if (!isCreate || reviewerChoice.value !== SUPERVISOR) { supervisorLoading.value = false; return }
  const assignee = form.value.assignee_id
  if (!assignee) { supervisorPreview.value = null; supervisorError.value = '请先选择负责人'; supervisorLoading.value = false; return }
  const version = ++supervisorVersion
  supervisorLoading.value = true; supervisorError.value = ''
  try {
    const { data } = await workApi.supervisor(assignee)
    if (version === supervisorVersion) supervisorPreview.value = data
  } catch (e) {
    if (version === supervisorVersion) { supervisorPreview.value = null; supervisorError.value = detail(e) }
  } finally {
    if (version === supervisorVersion) supervisorLoading.value = false
  }
}
watch([() => form.value.assignee_id, reviewerChoice], () => {
  clearTimeout(supervisorTimer)
  ++supervisorVersion
  supervisorPreview.value = null; supervisorError.value = ''
  if (!isCreate || reviewerChoice.value !== SUPERVISOR) { supervisorLoading.value = false; return }
  if (!form.value.assignee_id) { supervisorLoading.value = false; supervisorError.value = '请先选择负责人'; return }
  supervisorLoading.value = true
  supervisorTimer = setTimeout(loadSupervisor, 250)
}, { immediate: true })
async function loadRecommendations(){
 const version=++recommendationVersion
 clearTimeout(recommendationTimer)
 recommending.value=true;recommendationError.value=''
 try {const {data}=await workApi.recommendations(Object.fromEntries(['title','goal','description','deliverable_requirement','priority'].map(k=>[k,form.value[k]])));if(version===recommendationVersion){recommendations.value=data;if(data.length&&!form.value.assignee_id){form.value.assignee_id=data[0].user_id;if(isCreate)reviewerChoice.value=SUPERVISOR}}}
 catch {if(version===recommendationVersion){recommendations.value=[];recommendationError.value='推荐暂不可用，可继续手动选择负责人。'}}
 finally {if(version===recommendationVersion)recommending.value=false}
}
watch(()=>[form.value.title,form.value.goal,form.value.description,form.value.deliverable_requirement,form.value.priority],()=>{
 ++recommendationVersion;clearTimeout(recommendationTimer);recommendations.value=[];recommendationError.value=''
 if(!form.value.title.trim()&&!form.value.goal.trim()){recommending.value=false;return}
 recommending.value=true;recommendationTimer=setTimeout(loadRecommendations,500)
},{immediate:true})
onBeforeUnmount(()=>{++recommendationVersion;clearTimeout(recommendationTimer);clearTimeout(supervisorTimer);++supervisorVersion})
async function save() {
  if (busy.value || supervisorBlocked.value) return
  busy.value = true; error.value = ''
  try {
    const useSupervisor = isCreate && reviewerChoice.value === SUPERVISOR
    const payload = {...form.value, project_id: form.value.project_id || null,
      reviewer_mode: useSupervisor ? 'supervisor' : 'user',
      reviewer_id: useSupervisor ? null : (reviewerChoice.value || null),
      due_at: due.value ? new Date(due.value).toISOString() : null,
      planned_start_at: plannedStart.value ? new Date(plannedStart.value).toISOString() : null}
    if (!props.work && !props.candidate && props.conversationId) payload.source_conversation_id = props.conversationId
    const { data } = props.work ? await workApi.update(props.work.id, payload) : props.candidate
      ? await workApi.accept(props.candidate.id, payload) : await workApi.create(payload)
    emit('saved', data)
  } catch (e) { error.value = detail(e) === '无法解析上级验收人'
    ? '保存失败，请检查必填项和负责人、验收人'
    : detail(e) }
  finally { busy.value = false }
}
</script>
<style>
.work-overlay{position:fixed;inset:0;background:var(--overlay);z-index:1000;display:flex;align-items:center;justify-content:center;padding:20px}
.work-editor{background:var(--surface-dialog);color:var(--text);border:1px solid var(--border);border-radius:var(--radius);padding:26px;width:min(620px,100%);max-height:90dvh;overflow:auto;box-shadow:var(--shadow-dialog);display:grid;gap:14px}
.work-editor header,.work-editor footer{display:flex;justify-content:space-between;align-items:center;gap:12px}.work-editor h2{font-size:20px;margin:0}.work-editor footer{justify-content:flex-end;margin-top:8px}.work-editor label{display:grid;gap:7px;font-size:13px;font-weight:500}.work-editor input,.work-editor textarea{width:100%;box-sizing:border-box}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.work-editor input,.work-editor textarea,.work-page input,.work-page textarea{border:1px solid var(--border);border-radius:var(--radius-sm);padding:10px 12px;background:var(--surface);color:var(--text);font:inherit}.work-editor .search-select-trigger{border-radius:var(--radius-sm);padding:10px 12px}.work-editor button,.work-page button,.work-candidates button{border:1px solid var(--border);border-radius:var(--radius-sm);padding:9px 14px;background:var(--surface);color:var(--text);cursor:pointer;font:inherit}.work-editor button:disabled,.work-page button:disabled,.work-candidates button:disabled{opacity:.5;cursor:wait}.work-editor .primary,.work-page .primary{background:var(--theme-button-background);color:var(--primary-text);border-color:var(--theme-button-border)}.work-error{color:var(--danger);font-size:13px}.hint{color:var(--text3);font-size:12px;margin:0;line-height:1.6}@media(max-width:640px){.form-grid{grid-template-columns:1fr}.work-editor{padding:18px}}
.reviewer-hint{margin:-6px 0 0;color:var(--text2);font-size:12px;line-height:18px}
.reviewer-hint.error{color:var(--danger)}
</style>
