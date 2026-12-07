<template>
  <div class="dept-picker">
    <input v-model="query" class="dept-search" placeholder="搜索部门名称" aria-label="搜索部门" />
    <div class="dept-list" role="group" aria-label="选择部门">
      <label v-for="unit in visibleUnits" :key="unit.id" class="dept-row" :class="{ disabled: unit.status !== 'active' }" :style="{ paddingLeft: (unit.depth * 16 + 8) + 'px' }">
        <input type="checkbox" :checked="selected.includes(unit.id)" :disabled="unit.status !== 'active'" @change="toggle(unit.id)" />
        <span class="dept-name">{{ unit.name }}<small class="dept-manager">{{ managerLabel(unit) }}</small></span>
        <small>{{ countOf(unit.id) }} 人<template v-if="unit.status !== 'active'"> · 已停用</template></small>
      </label>
      <p v-if="!units.length" class="dept-empty">当前空间还没有部门，请先在「工作空间 → 组织架构」维护部门与成员归属。</p>
      <p v-else-if="!visibleUnits.length" class="dept-empty">没有匹配的部门。</p>
    </div>
    <p class="dept-summary">
      已选 {{ selected.length }} 个部门，含下级共 <strong>{{ totalMembers.length }}</strong> 名有效成员。
      <template v-if="totalMembers.length">（{{ previewNames }}）</template>
      未分配部门的成员不参与部门派发。
    </p>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { membersInUnits, orderedUnits, unitPath } from '../utils/orgUnits'

const props = defineProps({
  units: { type: Array, default: () => [] },
  members: { type: Array, default: () => [] },
  modelValue: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue'])
const query = ref('')

const ordered = computed(() => orderedUnits(props.units))
const paths = computed(() => new Map(props.units.map(unit => [unit.id, unitPath(unit.id, props.units)])))
const visibleUnits = computed(() => {
  const text = query.value.trim().toLowerCase()
  if (!text) return ordered.value
  return ordered.value.filter(unit => `${unit.name} ${paths.value.get(unit.id) || ''} ${managerLabel(unit)}`.toLowerCase().includes(text))
})
const selected = computed(() => props.modelValue || [])
const memberNames = computed(() => new Map(props.members.map(member => [member.user_id, member.display_name])))
const totalMembers = computed(() => membersInUnits(selected.value, props.units, props.members))
const previewNames = computed(() => {
  const names = totalMembers.value.slice(0, 6).map(member => member.display_name)
  return names.join('、') + (totalMembers.value.length > names.length ? '…' : '')
})

function countOf(unitId) {
  return membersInUnits([unitId], props.units, props.members).length
}

function managerLabel(unit) {
  if (!unit.manager_user_id) return '未设置负责人'
  return `负责人：${memberNames.value.get(unit.manager_user_id) || '已停用成员'}`
}

function toggle(unitId) {
  const next = selected.value.includes(unitId)
    ? selected.value.filter(id => id !== unitId)
    : [...selected.value, unitId]
  emit('update:modelValue', next)
}
</script>

<style scoped>
.dept-picker { display: grid; gap: 8px; font-size: 13px; line-height: 1.5; }
.dept-search { width: 100%; box-sizing: border-box; padding: 8px 11px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); color: var(--text); font: inherit; font-size: 13px; }
.dept-list { max-height: 220px; overflow: auto; border: 1px solid var(--border); border-radius: 8px; padding: 6px; background: var(--surface); }
.dept-row { display: flex; align-items: center; gap: 8px; padding: 6px 8px; border-radius: 6px; color: var(--text); font-size: 13px; cursor: pointer; }
.dept-row:hover { background: var(--surface2); }
.dept-row.disabled { opacity: .55; cursor: not-allowed; }
.dept-row input { width: auto; margin: 0; }
.dept-name { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.dept-row small { color: var(--text2); white-space: nowrap; font-size: 12px; }
.dept-row small.dept-manager { display: block; color: var(--text3); font-size: 11px; white-space: normal; line-height: 1.5; }
.dept-summary { margin: 0; color: var(--text2); font-size: 12px; line-height: 1.7; }
.dept-summary strong { color: var(--text); }
.dept-empty { margin: 6px; color: var(--text2); font-size: 12px; }
</style>