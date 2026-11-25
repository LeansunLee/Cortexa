<template>
  <div class="work-gantt">
    <p v-if="!rows.length" class="gantt-empty muted">项目还没有带时间的工作；在「工作」tab 创建并设置起止时间后，这里会展示甘特图。</p>
    <div v-else class="gantt-scroll">
      <div class="gantt-inner" :style="{ width: labelWidth + chartWidth + 'px' }">
        <!-- 表头：月份 + 日/周刻度 -->
        <div class="gantt-head">
          <div class="gantt-label head-label">任务</div>
          <div class="gantt-ticks" :style="{ width: chartWidth + 'px' }">
            <span v-for="t in ticks" :key="'m' + t.key" class="gantt-tick month"
                  :class="{ major: t.monthStart }" :style="{ left: t.left + 'px', width: t.width + 'px' }">{{ t.monthStart ? t.monthLabel : '' }}</span>
            <span v-for="t in ticks" :key="'d' + t.key" class="gantt-tick day"
                  :style="{ left: t.left + 'px', width: t.width + 'px' }">{{ t.dayLabel }}</span>
          </div>
        </div>
        <!-- 任务行 -->
        <div v-for="r in rows" :key="r.id" class="gantt-row" :class="{ dim: r.done }" @click="open(r)">
          <div class="gantt-label">
            <span class="gantt-title">{{ r.title }}</span>
            <span class="gantt-sub">{{ r.assignee_name }}</span>
          </div>
          <div class="gantt-track" :style="{ width: chartWidth + 'px' }">
            <span v-if="todayLeft !== null" class="gantt-line today" :style="{ left: todayLeft + 'px' }"></span>
            <span v-if="dueLeft !== null" class="gantt-line due" :style="{ left: dueLeft + 'px' }"></span>
            <div v-if="r.barLeft !== null" class="gantt-bar" :class="r.tone"
                 :style="{ left: r.barLeft + 'px', width: r.barWidth + 'px' }"
                 @mouseenter="hover = r" @mouseleave="hover = null">
              <span v-if="r.actualLeft !== null" class="gantt-actual"
                    :style="{ left: r.actualLeft - r.barLeft + 'px', width: r.actualWidth + 'px' }"></span>
              <div v-if="hover && hover.id === r.id" class="gantt-tip" @mouseenter="hover = null">
                <b>{{ r.title }}</b>
                <span>{{ r.assignee_name }} · {{ statusLabels[r.status] || r.status }}{{ r.overdue ? ' · 已逾期' + r.overdueDays + '天' : '' }}</span>
                <span>计划：{{ fmtDate(r.start) }} → {{ r.end ? fmtDate(r.end) : '未设置截止' }}</span>
                <span v-if="r.actualStart">实际：{{ fmtDate(r.actualStart) }} → {{ r.actualEnd ? fmtDate(r.actualEnd) : '进行中' }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'

const props = defineProps({
  tasks: { type: Array, default: () => [] },   // timeline 接口的 tasks，已按当前排序键排好
  projectDueAt: { type: String, default: null },
})
const router = useRouter()

const DAY = 86400000
const PX_PER_DAY = 26
const LABEL_WIDTH = 190
const statusLabels = { draft: '草稿', pending: '待处理', todo: '待开始', in_progress: '进行中', review: '待验收', completed: '已完成', rejected: '退回修改', cancelled: '已取消' }

const fmtDate = v => v ? new Date(v).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) : ''

const parsed = computed(() => props.tasks.map(t => ({
  ...t,
  start: t.planned_start_at || t.created_at,
  end: t.due_at,
  actualStart: t.started_at,
  actualEnd: t.completed_at,
  done: t.status === 'completed' || t.status === 'cancelled',
})))

// 时间范围：所有任务的开始/截止 + 项目截止 + 今日，前后各留 1 天
const range = computed(() => {
  const cands = []
  for (const r of parsed.value) {
    if (r.start) cands.push(new Date(r.start).getTime())
    if (r.end) cands.push(new Date(r.end).getTime())
  }
  if (props.projectDueAt) cands.push(new Date(props.projectDueAt).getTime())
  cands.push(Date.now())
  if (!cands.length) return null
  const from = Math.min(...cands) - DAY, to = Math.max(...cands) + DAY
  return { from, to, days: Math.max(1, Math.ceil((to - from) / DAY)) }
})

const chartWidth = computed(() => range.value ? range.value.days * PX_PER_DAY : 0)
const labelWidth = LABEL_WIDTH

// 刻度：跨度 ≤70 天按日，否则按周
const ticks = computed(() => {
  if (!range.value) return []
  const { from, days } = range.value
  const step = days <= 70 ? DAY : 7 * DAY
  const out = []
  for (let t = from, i = 0; t < from + days * DAY && i < 400; t += step, i++) {
    const d = new Date(t)
    const prev = out[out.length - 1]
    out.push({
      key: t, left: i * step / DAY * PX_PER_DAY, width: step / DAY * PX_PER_DAY,
      monthStart: !prev || new Date(prev.key).getMonth() !== d.getMonth(),
      monthLabel: `${d.getMonth() + 1}月`,
      dayLabel: `${d.getMonth() + 1}/${d.getDate()}`,
    })
  }
  return out
})

const xAt = ts => range.value ? Math.max(0, (ts - range.value.from) / DAY * PX_PER_DAY) : null

const todayLeft = computed(() => xAt(Date.now()))
const dueLeft = computed(() => props.projectDueAt ? xAt(new Date(props.projectDueAt).getTime()) : null)

const toneOf = r => {
  if (r.status === 'completed') return 'done'
  if (r.overdue) return 'overdue'
  if (r.status === 'in_progress' || r.status === 'review') return 'active'
  return 'idle'
}

const rows = computed(() => parsed.value.map(r => {
  const startTs = r.start ? new Date(r.start).getTime() : null
  const endTs = r.end ? new Date(r.end).getTime() : null
  const barLeft = startTs !== null ? xAt(startTs) : null
  const barWidth = startTs !== null && endTs !== null ? Math.max(4, (endTs - startTs) / DAY * PX_PER_DAY) : (startTs !== null ? PX_PER_DAY : null)
  const aStart = r.actualStart ? new Date(r.actualStart).getTime() : null
  const aEnd = r.actualEnd ? new Date(r.actualEnd).getTime() : (aStart !== null && !r.done ? Date.now() : null)
  const actualLeft = aStart !== null ? xAt(aStart) : null
  const actualWidth = aStart !== null && aEnd !== null ? Math.max(2, (aEnd - aStart) / DAY * PX_PER_DAY) : null
  const overdueDays = r.overdue && endTs ? Math.max(1, Math.ceil((Date.now() - endTs) / DAY)) : 0
  return { ...r, tone: toneOf(r), barLeft, barWidth, actualLeft, actualWidth, overdueDays }
}))

const open = r => router.push(`/works/${r.id}`)
</script>

<style scoped>
.work-gantt { font-size: 13px; }
.gantt-empty { padding: 24px 0; }
.muted { color: var(--text2); }
.gantt-scroll { overflow: auto; max-height: 460px; border: 1px solid var(--border); border-radius: 8px; }
.gantt-inner { position: relative; }
.gantt-head { position: sticky; top: 0; z-index: 2; display: flex; background: var(--surface-card); border-bottom: 1px solid var(--border); }
.gantt-label { position: sticky; left: 0; z-index: 1; flex: none; width: 190px; padding: 0 10px; background: var(--surface-card);
  border-right: 1px solid var(--border); display: flex; flex-direction: column; justify-content: center; overflow: hidden; }
.head-label { height: 40px; font-weight: 550; color: var(--text2); justify-content: center; }
.gantt-ticks { position: relative; height: 40px; }
.gantt-tick { position: absolute; top: 0; border-left: 1px solid var(--border); padding-left: 4px; color: var(--text3); overflow: hidden; white-space: nowrap; }
.gantt-tick.month { height: 20px; font-weight: 550; color: var(--text2); }
.gantt-tick.day { top: 20px; height: 20px; font-size: 11px; }
.gantt-tick.month.major { border-left-color: var(--primary); }
.gantt-row { display: flex; height: 36px; border-bottom: 1px solid var(--border); cursor: pointer; }
.gantt-row:hover { background: var(--surface2); }
.gantt-row:hover .gantt-label { background: var(--surface2); }
.gantt-row.dim { opacity: .55; }
.gantt-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gantt-sub { font-size: 11px; color: var(--text3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.gantt-track { position: relative; flex: none; height: 100%; }
.gantt-line { position: absolute; top: 0; bottom: 0; width: 1px; }
.gantt-line.today { background: var(--primary); opacity: .55; }
.gantt-line.due { background: var(--danger); opacity: .4; }
.gantt-bar { position: absolute; top: 9px; height: 17px; border-radius: 5px; }
/* 状态色全部由主题主色派生，随主题切换自动重着色 */
.gantt-bar.done { background: color-mix(in srgb, var(--primary) 45%, var(--text3)); }
.gantt-bar.active { background: var(--primary); }
.gantt-bar.overdue { background: var(--danger); } /* 逾期保留全站警示红 */
.gantt-bar.idle { background: color-mix(in srgb, var(--primary) 22%, var(--text3)); }
.gantt-actual { position: absolute; top: 0; height: 100%; border-radius: 5px;
  background: color-mix(in srgb, var(--surface) 62%, transparent); }
.gantt-tip { position: absolute; bottom: 22px; left: 0; z-index: 5; display: flex; flex-direction: column; gap: 2px;
  min-width: 220px; padding: 8px 10px; border-radius: 8px; font-size: 12px; line-height: 1.5; pointer-events: none;
  background: var(--surface-dialog, var(--surface)); border: 1px solid var(--border); box-shadow: 0 8px 24px rgba(15,23,42,.18); }
.gantt-tip b { font-size: 12.5px; }
.gantt-tip span { color: var(--text2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
