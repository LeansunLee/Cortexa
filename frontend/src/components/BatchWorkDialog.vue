<template>
  <Teleport v-if="pageTabActive" to="body">
    <Transition name="modal" appear @after-leave="emit('close')">
    <div v-if="present" class="batch-overlay" @click.self="requestClose">
      <form class="batch-editor" role="dialog" aria-modal="true" aria-labelledby="batch-editor-title" @submit.prevent="save">
        <header><h2 id="batch-editor-title">批量派发工作</h2><button type="button" @click="requestClose" aria-label="关闭">×</button></header>

        <label>所属项目<SearchSelect v-model="form.project_id" :options="projectOptions" placeholder="不属于项目" aria-label="所属项目" /></label>
        <label>标题 <input v-model="form.title" required maxlength="200" autofocus /></label>
        <label>执行目标 <textarea v-model="form.goal" required maxlength="2000" rows="3" placeholder="写清业务口径、边界和要达成的结果" /></label>
        <label>交付要求 <textarea v-model="form.deliverable_requirement" maxlength="2000" rows="2" placeholder="需要提交什么结果，如何验收" /></label>
        <label>补充说明 <textarea v-model="form.description" maxlength="4000" rows="2" placeholder="背景或补充口径（可选）" /></label>

        <div class="target-block">
          <span class="field-label">派发部门（含下级）</span>
          <DepartmentPicker v-model="form.unit_ids" :units="units" :members="members" />
        </div>

        <div class="form-grid">
          <label>验收人<SearchSelect v-model="reviewerChoice" :options="reviewerOptions" placeholder="选择验收人" aria-label="验收人" /></label>
          <label>优先级<SearchSelect v-model="form.priority" :options="priorityOptions" aria-label="优先级" /></label>
          <label>计划开始<input v-model="plannedStart" type="datetime-local" aria-label="计划开始时间" /></label>
          <label>截止时间<input v-model="due" type="datetime-local" aria-label="截止时间" /></label>
        </div>
        <p v-if="reviewerChoice === SUPERVISOR" class="reviewer-hint">按各成员所属部门负责人验收；无上级时由本人验收。</p>

        <p class="hint">当前将派发 <strong>{{ targets.length }}</strong> 名有效成员。</p>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <footer>
          <button type="button" class="btn btn-ghost" @click="requestClose">取消</button>
          <button type="submit" class="btn btn-primary" :disabled="busy || !targets.length || !form.title.trim() || !form.goal.trim()">
            {{ busy ? '派发中…' : `派发 ${targets.length} 件工作` }}
          </button>
        </footer>
      </form>
    </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { computed, inject as injectPageTab, onMounted, reactive, ref } from 'vue'
import api, { workApi } from '../api'
import SearchSelect from './SearchSelect.vue'
import DepartmentPicker from './DepartmentPicker.vue'
import { membersInUnits } from '../utils/orgUnits'

const pageTabActive = injectPageTab('pageTabActive', true)
const props = defineProps({ projectId: { type: String, default: '' } })
const emit = defineEmits(['close', 'saved'])
const present = ref(true)
function requestClose() { present.value = false }

const units = ref([]), members = ref([]), projects = ref([])
const error = ref(''), busy = ref(false), due = ref(''), plannedStart = ref('')
const SUPERVISOR = '__supervisor__'
const reviewerChoice = ref(SUPERVISOR)
const form = reactive({
  project_id: props.projectId || '', title: '', goal: '', description: '',
  deliverable_requirement: '', unit_ids: [], priority: 'P2',
})
const priorityOptions = [
  { value: 'P0', label: 'P0 · 紧急' }, { value: 'P1', label: 'P1 · 高' },
  { value: 'P2', label: 'P2 · 普通' }, { value: 'P3', label: 'P3 · 低' },
]
const projectOptions = computed(() => [
  { value: '', label: '不属于项目' },
  ...projects.value.filter(project => project.status !== 'archived').map(project => ({ value: project.id, label: project.title })),
])
const reviewerOptions = computed(() => [
  { value: SUPERVISOR, label: '上级（部门负责人）' },
  ...members.value.map(member => ({ value: member.user_id, label: member.display_name })),
])
const targets = computed(() => membersInUnits(form.unit_ids, units.value, members.value))

function detail(e) {
  const data = e?.response?.data?.detail
  if (typeof data === 'string') return data
  if (Array.isArray(data)) return data.map(item => item.msg || item).join('；')
  return e?.message || '操作失败'
}

onMounted(async () => {
  const [unitResult, memberResult, projectResult] = await Promise.allSettled([
    api.get('/organization/units'),
    api.get('/organization/members'),
    api.get('/projects'),
  ])
  if (unitResult.status === 'fulfilled') units.value = unitResult.value.data
  if (memberResult.status === 'fulfilled') members.value = memberResult.value.data
  if (projectResult.status === 'fulfilled') projects.value = projectResult.value.data
})

async function save() {
  if (!targets.value.length) { error.value = '所选部门（含下级）没有有效成员'; return }
  busy.value = true; error.value = ''
  try {
    const { data } = await workApi.batch({
      project_id: form.project_id || null,
      title: form.title.trim(),
      goal: form.goal.trim(),
      description: form.description || '',
      deliverable_requirement: form.deliverable_requirement || '',
      unit_ids: [...form.unit_ids],
      reviewer_mode: reviewerChoice.value === SUPERVISOR ? 'supervisor' : 'user',
      reviewer_id: reviewerChoice.value === SUPERVISOR ? null : (reviewerChoice.value || null),
      priority: form.priority,
      due_at: due.value ? new Date(due.value).toISOString() : null,
      planned_start_at: plannedStart.value ? new Date(plannedStart.value).toISOString() : null,
    })
    emit('saved', { count: data.count, skipped: data.skipped?.length || 0 })
  } catch (e) { error.value = detail(e) } finally { busy.value = false }
}
</script>

<style scoped>
.batch-overlay { position: fixed; inset: 0; z-index: 1100; background: var(--overlay); backdrop-filter: var(--glass-reading-backdrop, blur(8px)); display: grid; place-items: center; padding: 20px; }
.batch-editor { width: min(680px, 100%); max-height: 88dvh; overflow: auto; box-sizing: border-box; padding: 22px 24px; background: var(--surface-dialog); color: var(--text); border: 1px solid var(--border); border-radius: var(--radius); box-shadow: var(--shadow-dialog); }
.batch-editor header { display: flex; align-items: center; justify-content: space-between; }
.batch-editor h2 { margin: 0; font-size: 17px; }
.batch-editor header button { border: 0; background: transparent; color: var(--text2); font-size: 22px; cursor: pointer; line-height: 1; }
.batch-editor label { display: grid; gap: 6px; margin: 12px 0; color: var(--text2); font-size: 13px; }
.batch-editor input, .batch-editor textarea { box-sizing: border-box; width: 100%; padding: 9px 11px; border: 1px solid var(--border); border-radius: 8px; color: var(--text); background: var(--surface); font: inherit; }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
@media (max-width: 640px) { .form-grid { grid-template-columns: 1fr; } }
.target-block { display: grid; gap: 6px; margin: 14px 0; }
.reviewer-hint { margin: -4px 0 0; color: var(--text2); font-size: 12px; line-height: 18px; }
.field-label { color: var(--text2); font-size: 13px; }
.hint { color: var(--text2); font-size: 12px; line-height: 1.7; margin: 6px 0; }
.error { color: var(--danger); }
footer { display: flex; justify-content: flex-end; gap: 10px; margin-top: 10px; }
</style>