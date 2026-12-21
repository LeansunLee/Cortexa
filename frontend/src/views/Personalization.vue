<template>
  <div class="settings">
    <!-- Theme Color -->
    <div class="card">
      <div class="theme-card-heading">
        <div>
          <div class="card-header">
            <span class="card-title"><Palette :size="18" /> 主题色</span>
          </div>
          <p class="card-desc">{{ themeColors.length }} 种精选配色：纯色、撞色、渐变、玻璃与纹理，也可以调出自己的专属组合。</p>
        </div>
      </div>
      <div class="theme-switchers">
        <div class="theme-group-tabs" role="tablist" aria-label="配色风格">
          <button v-for="group in themeGroups" :key="group.id" type="button"
                  :id="`theme-tab-${group.id}`" role="tab" :aria-selected="activeThemeGroup === group.id"
                  :tabindex="activeThemeGroup === group.id ? 0 : -1" aria-controls="theme-color-panel"
                  :class="['theme-group-tab', { active: activeThemeGroup === group.id }]"
                  @click="activeThemeGroup = group.id" @keydown="switchThemeGroup($event)">
            {{ group.name }} <span>{{ group.colors.length }}</span>
          </button>
        </div>
        <fieldset class="appearance-setting" aria-label="全局外观">
          <div class="appearance-options">
            <button v-for="option in appearanceOptions" :key="option.value" type="button"
                    :class="['appearance-option', { active: appearance === option.value }]"
                    :aria-pressed="appearance === option.value" @click="selectAppearance(option.value)">
              <Sun v-if="option.value === 'light'" :size="16" />
              <Moon v-else-if="option.value === 'dark'" :size="16" />
              <Monitor v-else :size="16" />
              {{ option.label }}
            </button>
          </div>
        </fieldset>
      </div>
      <div v-if="activeThemeGroup === 'solid'" class="texture-categories solid-categories" aria-label="纯色灵感分类">
        <button v-for="category in solidCategories" :key="category" type="button" :aria-pressed="solidCategory === category" @click="solidCategory = category">{{ category }}</button>
      </div>
      <div v-if="activeThemeGroup === 'texture'" class="texture-categories" aria-label="纹理灵感分类">
        <button v-for="category in ['全部', ...textureCategories]" :key="category" type="button" :aria-pressed="textureCategory === category" @click="textureCategory = category">{{ category }}</button>
      </div>
      <div v-if="activeThemeGroup === 'glass'" class="glass-finishes texture-categories" aria-label="玻璃质感">
        <button v-for="finish in glassFinishes" :key="finish.value" type="button" :aria-pressed="glassFinish === finish.value" @click="selectGlassFinish(finish.value)">{{ finish.label }}</button>
      </div>
      <label v-if="activeThemeGroup === 'glass'" class="glass-glow-control">
        <span>边缘泛光强度</span>
        <input type="range" min="0" max="100" step="1" :value="glassGlow" aria-label="边缘泛光强度" @input="selectGlassGlow(Number($event.target.value))" />
        <output>{{ glassGlow }}%</output>
      </label>
      <div id="theme-color-panel" class="theme-colors" role="tabpanel" :aria-labelledby="`theme-tab-${activeThemeGroup}`">
        <button v-for="color in visibleThemeColors" :key="color.value + (color.accent || '') + (color.texture || '')" type="button"
             :class="['theme-color-item', { active: isSelected(color) }]"
             :aria-pressed="isSelected(color)"
             @click="selectTheme(color)">
          <span class="color-preview" :style="swatchStyle(activeThemeGroup === 'glass' ? { ...color, finish: glassFinish, glow: glassGlow } : color)">
            <Check v-if="isSelected(color)" class="color-check" :size="14" />
          </span>
          <span class="color-name">{{ color.name }}</span>
          <span class="color-note">{{ color.note }}</span>
        </button>
        <button type="button" :class="['theme-color-item', { active: isCustomSelected }]"
             :aria-pressed="isCustomSelected"
             :aria-expanded="isCustomizableGroup ? customPairOpen : undefined"
             @click="isCustomizableGroup ? openCustomPair() : $refs.customColor.click()">
          <span class="color-preview custom-preview"><span class="custom-preview-center"><Palette :size="20" /></span></span>
          <span class="color-name">{{ activeThemeGroup === 'texture' ? '自定义纹理' : activeThemeGroup === 'glass' ? '自定义玻璃' : activeThemeGroup === 'gradient' ? '自定义渐变' : isPairGroup ? '自定义拼色' : '自定义' }}</span>
          <span class="color-note">{{ activeThemeGroup === 'texture' ? '主色 × 材质纹样' : activeThemeGroup === 'glass' ? '选择玻璃颜色' : activeThemeGroup === 'gradient' ? '起色 → 终色' : isPairGroup ? '主色 × 搭配色' : '打开色盘' }}</span>
        </button>
        <input ref="customColor" type="color" :value="tempTheme.value" aria-label="自定义主题色"
               @input="selectTheme({ value: $event.target.value })" class="custom-color-input" tabindex="-1" />
      </div>
      <div v-if="isPairGroup && customPairOpen" class="custom-pair-editor">
        <label class="pair-color-field">{{ activeThemeGroup === 'gradient' ? '起始色' : '主色' }}
          <input type="color" :aria-label="activeThemeGroup === 'gradient' ? '渐变起始色' : '拼色主色'" :value="tempTheme.value" @input="updatePair('value', $event)" />
          <span>{{ tempTheme.value }}</span>
        </label>
        <button type="button" class="btn btn-ghost btn-sm" @click="swapPair">交换两色</button>
        <label class="pair-color-field">{{ activeThemeGroup === 'gradient' ? '结束色' : '搭配色' }}
          <input type="color" :aria-label="activeThemeGroup === 'gradient' ? '渐变结束色' : '拼色搭配色'" :value="tempTheme.accent" @input="updatePair('accent', $event)" />
          <span>{{ tempTheme.accent }}</span>
        </label>
      </div>
      <div v-if="activeThemeGroup === 'texture' && customPairOpen" class="custom-pair-editor">
        <label class="pair-color-field">主色
          <input type="color" aria-label="纹理主色" :value="tempTheme.value" @input="updatePair('value', $event)" />
          <span>{{ tempTheme.value }}</span>
        </label>
        <label class="pair-color-field">纹样
          <SearchSelect
            :model-value="tempTheme.texture"
            aria-label="纹理样式"
            placeholder="选择纹样"
            :options="textureOptions"
            @change="value => tempTheme = { ...tempTheme, texture: value }"
          />
        </label>
      </div>
      <div v-if="activeThemeGroup === 'glass' && customPairOpen" class="custom-pair-editor">
        <label class="pair-color-field">玻璃颜色
          <input type="color" aria-label="自定义玻璃颜色" :value="tempTheme.value" @input="updatePair('value', $event)" />
          <span>{{ tempTheme.value }}</span>
        </label>
      </div>
      <div class="theme-demo" :style="previewVariables">
        <div class="theme-demo-top">
          <div class="theme-demo-info">
            <span class="theme-demo-swatch" :style="swatchStyle(tempTheme)"></span>
            <div><strong aria-live="polite">{{ selectedColor?.name || (tempTheme.mode === 'texture' ? '自定义纹理' : tempTheme.mode === 'glass' ? '自定义玻璃' : tempTheme.mode === 'gradient' ? '自定义渐变' : tempTheme.accent ? '自定义拼色' : '自定义颜色') }}</strong><span class="theme-demo-caption">应用效果预览</span></div>
          </div>
          <div class="theme-demo-controls">
            <span class="theme-demo-tag">{{ tempTheme.accent ? '搭配色标签' : '已选中' }}</span>
            <span class="theme-demo-link">主题文字</span>
            <span class="theme-demo-button">主要按钮 <Check :size="14" /></span>
          </div>
        </div>
        <div class="theme-demo-grid" aria-label="常用控件效果预览">
          <div class="theme-demo-field">
            <span class="theme-demo-field-title">下拉列表</span>
            <SearchSelect v-model="previewSelect" :options="previewTabs" searchable aria-label="预览下拉列表" />
          </div>
          <label class="theme-demo-field">
            <span class="theme-demo-field-title">文本框</span>
            <input v-model="previewText" class="form-input" type="text" aria-label="预览文本框" placeholder="输入文本" />
          </label>
          <div class="theme-demo-field">
            <span class="theme-demo-field-title">复选框</span>
            <label class="theme-demo-choice"><input v-model="previewChecked" type="checkbox" /> 启用选项</label>
          </div>
          <div class="theme-demo-field">
            <span id="theme-preview-radio-label" class="theme-demo-field-title">单选框</span>
            <div class="theme-demo-choice-row" role="radiogroup" aria-labelledby="theme-preview-radio-label">
              <label class="theme-demo-choice"><input v-model="previewRadio" type="radio" value="first" name="theme-preview-radio" /> 选项一</label>
              <label class="theme-demo-choice"><input v-model="previewRadio" type="radio" value="second" name="theme-preview-radio" /> 选项二</label>
            </div>
          </div>
          <div class="theme-demo-field theme-demo-switch-field">
            <span class="theme-demo-field-title">开关</span>
            <label class="theme-demo-switch capability-switch">
              <input v-model="previewSwitch" type="checkbox" role="switch" aria-label="预览开关" />
              <span class="capability-switch-track" aria-hidden="true"></span>
              <span>{{ previewSwitch ? '已开启' : '已关闭' }}</span>
            </label>
          </div>
          <div class="theme-demo-field">
            <span class="theme-demo-field-title">标签页</span>
            <div class="tabs theme-demo-tabs" role="tablist" aria-label="预览标签页">
              <button v-for="tab in previewTabs" :id="`theme-preview-tab-${tab.value}`" :key="tab.value" type="button" role="tab"
                      :class="['tab', { active: previewTab === tab.value }]" :aria-selected="previewTab === tab.value"
                      :tabindex="previewTab === tab.value ? 0 : -1" aria-controls="theme-preview-panel"
                      @click="previewTab = tab.value" @keydown="switchPreviewTab($event)">{{ tab.label }}</button>
            </div>
            <div id="theme-preview-panel" class="theme-demo-tab-panel" role="tabpanel" :aria-labelledby="`theme-preview-tab-${previewTab}`">{{ previewTab === 'first' ? '选项一的内容' : '选项二的内容' }}</div>
          </div>
        </div>
      </div>
      <p class="theme-preview-note">{{ tempTheme.mode === 'glass' ? (tempTheme.finish === 'frosted' ? '磨砂玻璃以乳白雾面、细颗粒和柔和漫反射弱化背景细节。' : '液态玻璃将背景融为饱和光斑、保证弹窗文字可读，以锐利亮边和折射高光勾勒轮廓。') : '纹理轻覆于主色按钮。' }} 主题色会从鼠标位置映射到玻璃表面，文字随明暗外观自动调整。</p>
      <div class="theme-actions">
        <span class="theme-hint" role="status">{{ themeSaveError || '已为你的账号自动保存，下次在此浏览器登录时继续使用。' }}</span>
        <button v-if="themeSaveError" class="btn btn-ghost btn-sm" @click="persistTheme">重试保存</button>
      </div>
    </div>

    <section v-if="can('conversation.debug')" class="card debug-preference">
      <div>
        <strong>对话调试</strong>
        <p>在聊天中查看调试过程。仅对你的账号生效。</p>
      </div>
      <label class="debug-switch">
        <input type="checkbox" v-model="debugEnabled" :disabled="debugSaving" @change="saveDebug" />
        <span>{{ debugEnabled ? '已开启' : '已关闭' }}</span>
      </label>
      <p v-if="debugError" role="alert">{{ debugError }}</p>
    </section>

    <!-- Robot Assistant (experimental) -->
    <div class="card">
      <div class="card-header">
        <span class="card-title"><Bot :size="18" /> 悬浮助手 <em class="robot-beta-tag">试验</em></span>
      </div>
      <p class="card-desc">页面右下角的悬浮机器人会跟随 Agent 任务与平台通知做出反馈。仅影响展示，不影响任何任务与通知功能。</p>
      <div class="robot-settings">
        <label class="robot-setting-row">
          <span>启用悬浮助手</span>
          <input type="checkbox" v-model="robotSettings.enabled" @change="saveRobotSettings" />
        </label>
        <label class="robot-setting-row">
          <span>漂浮动画</span>
          <input type="checkbox" v-model="robotSettings.animations" @change="saveRobotSettings" />
        </label>
        <button type="button" class="btn btn-ghost btn-sm" @click="resetRobotPosition">重置悬浮位置</button>
      </div>
      <div class="robot-preview">
        <div class="robot-preview-stage">
          <RobotArt :state="previewState" :animations="true" :theme="tempTheme" />
        </div>
        <div class="robot-preview-side">
          <span class="robot-preview-title">动作预览</span>
          <div class="tabs robot-preview-tabs">
            <button v-for="option in robotPreviewStates" :key="option.value" type="button" class="tab"
                    :class="{ active: previewState === option.value }" @click="previewState = option.value">{{ option.label }}</button>
          </div>
          <p class="robot-preview-hint">点击切换动作；形象配色实时跟随上方所选主题材质。</p>
        </div>
      </div>
    </div>

  </div>
</template>
<script setup>
import { Palette, Check, Sun, Moon, Monitor, Bot } from "lucide-vue-next"
import { ref, computed, watch, onMounted } from "vue"
import { can } from '../auth'
import { debugPreferenceApi } from '../api'
const debugEnabled = ref(false)
const debugSaving = ref(false)
const debugError = ref('')
onMounted(async () => {
  if (!can('conversation.debug')) return
  try { debugEnabled.value = Boolean((await debugPreferenceApi.get()).data.enabled) }
  catch { debugError.value = '调试设置加载失败，请刷新页面重试。' }
})
const saveDebug = async () => {
  debugSaving.value = true
  debugError.value = ''
  try {
    const { data } = await debugPreferenceApi.save(debugEnabled.value)
    window.dispatchEvent(new CustomEvent('conversation-debug-config', { detail: data }))
  } catch {
    debugEnabled.value = !debugEnabled.value
    debugError.value = '保存失败，请重试。'
  } finally { debugSaving.value = false }
}
import { themeGroups, themeColors, solidCategories, readTheme, saveTheme, themeVariables, swatchStyle, normalizeTheme } from "../utils/theme"
import { texturePresets, textureCategories } from "../utils/textures"
import { glassFinishes } from "../utils/glass"
import { appearanceOptions, readAppearance, saveAppearance } from "../utils/appearance"
import { readRobotSettings, writeRobotSettings, resetRobotSettings } from "../components/robot/settings"
import RobotArt from "../components/robot/RobotArt.vue"
const previewState = ref('idle')
const robotPreviewStates = [
  { value: 'idle', label: '待机' },
  { value: 'thinking', label: '思考' },
  { value: 'working', label: '执行' },
  { value: 'success', label: '成功' },
  { value: 'notification', label: '通知' },
  { value: 'waiting', label: '等待' },
  { value: 'error', label: '错误' },
  { value: 'sleeping', label: '休眠' },
]
const robotSettings = ref(readRobotSettings())
const saveRobotSettings = () => writeRobotSettings({
  enabled: robotSettings.value.enabled,
  animations: robotSettings.value.animations,
})
const resetRobotPosition = () => {
  const defaults = resetRobotSettings()
  robotSettings.value = { ...defaults }
  window.dispatchEvent(new CustomEvent('robot-assistant-reset'))
}
const tempTheme = ref(normalizeTheme(readTheme()))
const appearance = ref(readAppearance())
const selectAppearance = value => {
  appearance.value = value
  try {
    saveAppearance(value)
    themeSaveError.value = ''
  } catch {
    themeSaveError.value = '外观设置未能保存，请允许浏览器存储后重试。'
  }
}
const customPairOpen = ref(false)
const themeSaveError = ref('')
const activeThemeGroup = ref(['texture', 'glass', 'gradient'].includes(tempTheme.value.mode) ? tempTheme.value.mode : tempTheme.value.accent ? 'contrast' : 'solid')
const solidCategory = ref(themeGroups[0].colors.find(color => color.value === tempTheme.value.value)?.category || '经典')
const isPairGroup = computed(() => ['contrast', 'gradient'].includes(activeThemeGroup.value))
const isCustomizableGroup = computed(() => isPairGroup.value || ['texture', 'glass'].includes(activeThemeGroup.value))
const textureCategory = ref('全部')
const glassFinish = ref(tempTheme.value.finish === 'frosted' ? 'frosted' : 'clear')
const glassGlow = ref(tempTheme.value.glow ?? 20)
const selectGlassGlow = glow => {
  glassGlow.value = glow
  tempTheme.value = normalizeTheme({ value: tempTheme.value.value, mode: 'glass', finish: glassFinish.value, glow })
}
watch(activeThemeGroup, () => { customPairOpen.value = false })
const visibleThemeColors = computed(() => themeGroups.find(group => group.id === activeThemeGroup.value).colors.filter(color => activeThemeGroup.value === 'solid' ? color.category === solidCategory.value : activeThemeGroup.value !== 'texture' || textureCategory.value === '全部' || color.category === textureCategory.value))
const textureOptions = computed(() => texturePresets.map(texture => ({ value: texture.texture, label: texture.category + ' · ' + texture.name })))
const switchThemeGroup = (event) => {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const index = themeGroups.findIndex(group => group.id === activeThemeGroup.value)
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? themeGroups.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + themeGroups.length) % themeGroups.length
  activeThemeGroup.value = themeGroups[next].id
  document.getElementById(`theme-tab-${activeThemeGroup.value}`)?.focus()
}
const isSelected = color => color.value === tempTheme.value.value && (color.accent || '') === (tempTheme.value.accent || '') && (color.mode || '') === (tempTheme.value.mode || '') && (color.texture || '') === (tempTheme.value.texture || '')
const selectedColor = computed(() => themeColors.find(isSelected))
const isCustomSelected = computed(() => !selectedColor.value && (['texture', 'glass'].includes(activeThemeGroup.value) ? tempTheme.value.mode === activeThemeGroup.value : isPairGroup.value ? !!tempTheme.value.accent && (tempTheme.value.mode || 'contrast') === activeThemeGroup.value : !tempTheme.value.accent && !tempTheme.value.mode))
const selectTheme = color => { customPairOpen.value = false; tempTheme.value = normalizeTheme(color.mode === 'glass' ? { ...color, finish: glassFinish.value, ...(glassGlow.value !== 20 ? { glow: glassGlow.value } : {}) } : color) }
const selectGlassFinish = finish => {
  glassFinish.value = finish
  if (tempTheme.value.mode === 'glass') tempTheme.value = normalizeTheme({ ...tempTheme.value, finish })
}
const openCustomPair = () => {
  customPairOpen.value = !customPairOpen.value
  if (customPairOpen.value) tempTheme.value = normalizeTheme(activeThemeGroup.value === 'texture'
    ? { value: tempTheme.value.value, mode: 'texture', texture: tempTheme.value.texture || 'wood' }
    : activeThemeGroup.value === 'glass'
      ? { value: tempTheme.value.value, mode: 'glass', finish: glassFinish.value, ...(glassGlow.value !== 20 ? { glow: glassGlow.value } : {}) }
      : { value: tempTheme.value.value, accent: tempTheme.value.accent || '#F97316', mode: activeThemeGroup.value === 'gradient' ? 'gradient' : undefined })
}
const updatePair = (key, event) => { tempTheme.value = { ...tempTheme.value, [key]: event.target.value.toUpperCase() } }
const swapPair = () => { tempTheme.value = { ...tempTheme.value, value: tempTheme.value.accent, accent: tempTheme.value.value } }
const previewVariables = computed(() => themeVariables(tempTheme.value))
const previewSelect = ref('first')
const previewText = ref('示例文本')
const previewChecked = ref(true)
const previewRadio = ref('first')
const previewSwitch = ref(true)
const previewTabs = [{ value: 'first', label: '选项一' }, { value: 'second', label: '选项二' }]
const previewTab = ref('first')
const switchPreviewTab = event => {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const index = previewTabs.findIndex(tab => tab.value === previewTab.value)
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? previewTabs.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + previewTabs.length) % previewTabs.length
  previewTab.value = previewTabs[next].value
  document.getElementById(`theme-preview-tab-${previewTab.value}`)?.focus()
}

const persistTheme = () => {
  try {
    saveTheme(tempTheme.value)
    saveAppearance(appearance.value)
    themeSaveError.value = ''
  } catch {
    themeSaveError.value = '主题色未能保存，请允许浏览器存储后重试。'
  }
}
watch(tempTheme, persistTheme)

</script>
<style scoped>
.settings { padding: 0; max-width: 900px; }
.debug-preference { display:flex; align-items:center; justify-content:space-between; gap:20px; margin-bottom:20px; padding:20px; }
.debug-preference p { margin:6px 0 0; color:var(--text2); font-size:13px; }
.debug-switch { display:flex; align-items:center; gap:8px; white-space:nowrap; }
.settings h1 { font-size: 24px; font-weight: 700; margin: 0; }
.subtitle { color: var(--text3); margin: 4px 0 24px; font-size: 14px; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); padding: 20px; margin-bottom: 16px; }
.card-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.card-title { font-size: 16px; font-weight: 600; }
.card-desc { font-size: 13px; color: var(--text3); margin: 0 0 16px; }
.theme-card-heading { display: flex; align-items: flex-start; gap: 24px; }
.theme-card-heading > div { min-width: 0; }
.theme-switchers { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
.appearance-setting { flex: 0 0 auto; border: 0; margin: 0; padding: 0; }
.appearance-options { display: flex; gap: 4px; padding: 4px; border-radius: 10px; background: var(--surface2); }
.appearance-option { display: inline-flex; align-items: center; gap: 6px; min-height: 34px; padding: 6px 10px; border: 0; border-radius: 7px; background: transparent; color: var(--text2); cursor: pointer; font-size: 12px; }
.appearance-option:hover { color: var(--text); }
.appearance-option.active { color: var(--primary); background: var(--surface); box-shadow: var(--shadow); font-weight: 600; }
.appearance-option:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
.theme-group-tabs { display: inline-flex; flex-wrap: wrap; gap: 4px; padding: 4px; border-radius: 10px; background: var(--surface2); }
.theme-group-tab { display: flex; align-items: center; gap: 8px; padding: 7px 16px; border: 0; border-radius: 7px; font: inherit; font-size: 13px; color: var(--text2); background: transparent; cursor: pointer; }
.theme-group-tab span { font-size: 11px; opacity: .7; }
.theme-group-tab.active { background: var(--surface); color: var(--primary); font-weight: 600; box-shadow: 0 1px 4px #0000000a; }
.theme-group-tab:focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
.theme-colors { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; position: relative; }
.theme-color-item {
  display: flex; flex-direction: column; align-items: center; gap: 7px;
  cursor: pointer; padding: 12px 6px; border-radius: 12px; min-width: 0;
  border: 1px solid var(--border); background: var(--surface); font: inherit;
  transition: background .18s, border-color .18s;
}
.theme-color-item:hover { background: var(--surface2); border-color: var(--text3); }
.theme-color-item:focus-visible { outline: 2px solid var(--primary); outline-offset: 3px; }
.theme-color-item.active { border-color: var(--primary); background: var(--primary-light); }
.color-preview { position: relative; display: flex; align-items: center; justify-content: center; width: 44px; height: 44px; border-radius: 50%; border: 1px solid #0000000a; box-shadow: 0 2px 4px #00000008; }
.color-check { position: absolute; right: -4px; bottom: -4px; padding: 3px; box-sizing: content-box; border-radius: 50%; background: var(--primary); color: white; border: 2px solid var(--surface); }
.color-name { font-size: 12px; font-weight: 600; color: var(--text); }
.color-note { font-size: 10px; color: var(--text2); }
.custom-preview { background: conic-gradient(#D79BA8, #D9B888, #BCD09D, #90C4BC, #92B1D5, #B4A0CD, #D79BA8); }
.custom-preview-center { display: flex; align-items: center; justify-content: center; width: 30px; height: 30px; border-radius: 50%; background: var(--surface); color: var(--text2); }
.custom-color-input { position: absolute; bottom: 0; right: 0; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.custom-pair-editor { display: flex; flex-wrap: wrap; align-items: center; gap: 16px; padding: 16px; margin-top: 16px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface2); }
.pair-color-field { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--text2); }
.pair-color-field input { width: 42px; height: 34px; padding: 2px; border: 1px solid var(--border); border-radius: 6px; cursor: pointer; background: var(--surface); }
.pair-color-field span { font-size: 11px; font-variant-numeric: tabular-nums; }
.theme-demo { margin-top: 20px; padding: 16px; border: 1px solid var(--border); border-radius: 12px; }
.theme-demo-top { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }
.theme-demo-info, .theme-demo-controls { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.theme-demo-swatch { width: 42px; height: 42px; border: 1px solid #00000012; border-radius: 12px; }
.theme-demo-info strong { font-size: 13px; }
.theme-demo-caption { display: block; font-size: 11px; color: var(--text2); margin-top: 4px; }
.theme-demo-tag { background: var(--theme-tag-background, var(--accent-light)); color: var(--navigation-color, var(--accent)); padding: 5px 9px; border-radius: 6px; font-size: 12px; }
.theme-demo-link { color: var(--primary); font-size: 12px; }
.theme-demo-button { display: inline-flex; align-items: center; gap: 8px; background: var(--primary); color: var(--primary-text, white); border-radius: 8px; padding: 9px 12px; font-size: 12px; }
.theme-demo-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--border); }
.theme-demo-field { box-sizing: border-box; display: flex; flex-direction: column; justify-content: flex-start; gap: 10px; min-width: 0; min-height: 91px; margin: 0; padding: 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface2); color: var(--text); font-size: 12px; }
.theme-demo-field-title { display: block; padding: 0; color: var(--text2); font-size: 12px; font-weight: 600; line-height: 18px; }
.theme-demo-field :deep(.search-select), .theme-demo-field .form-input { box-sizing: border-box; width: 100%; min-width: 0; min-height: 38px; font: inherit; }
.theme-demo-field .form-input { padding: 9px 12px; border: 1px solid var(--border); border-radius: 10px; }
.theme-demo-choice-row { display: flex; gap: 12px; flex-wrap: wrap; }
.theme-demo-choice { display: inline-flex; align-items: center; gap: 6px; min-height: 24px; width: fit-content; color: var(--text); cursor: pointer; white-space: nowrap; }
.theme-demo-choice input { flex: none; margin: 0; cursor: pointer; }
.theme-demo-switch { position: relative; display: inline-flex; align-items: center; gap: 8px; width: fit-content; min-height: 24px; cursor: pointer; color: var(--text); }
.theme-demo-switch-field .theme-demo-switch { align-self: center; margin-block: auto; }
.theme-demo-switch input { position: absolute; width: 38px; height: 22px; margin: 0; opacity: 0; cursor: pointer; }
.theme-demo-switch .capability-switch-track { position: relative; display: block; flex: 0 0 38px; box-sizing: border-box; width: 38px; height: 22px; border-radius: 12px; background: var(--border); pointer-events: none; transition: background .15s; }
.theme-demo-switch .capability-switch-track::after { content: ''; position: absolute; top: 50%; left: 3px; display: block; width: 16px; height: 16px; margin: 0; border-radius: 50%; background: #fff; box-shadow: 0 1px 3px #0002; transform: translateY(-50%); transition: transform .15s; }
.theme-demo-switch input:checked + .capability-switch-track { background: var(--primary); }
.theme-demo-switch input:checked + .capability-switch-track::after { transform: translate(16px, -50%); }
.theme-demo-switch input:focus-visible + .capability-switch-track { outline: 2px solid var(--primary); outline-offset: 3px; }
.theme-demo-tabs { margin: 0; gap: 2px; }
.theme-demo-tabs .tab { padding: 5px 10px; font-size: 12px; }
.theme-demo-tab-panel { padding-top: 2px; color: var(--text2); font-size: 11px; }
.robot-beta-tag { margin-left: 6px; padding: 1px 6px; border-radius: 999px; font-size: 10px; font-style: normal; font-weight: 600; color: var(--primary); background: var(--primary-light); }
.theme-preview-note { margin: 10px 0 0; font-size: 11px; color: var(--text2); }
.robot-settings { display: flex; flex-wrap: wrap; align-items: center; gap: 16px; }
.robot-setting-row { display: inline-flex; align-items: center; gap: 8px; font-size: 13px; color: var(--text2); }
.robot-setting-row input { cursor: pointer; }
.robot-preview { display: flex; align-items: center; gap: 18px; margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--border); }
.robot-preview-stage { flex: none; width: 132px; }
.robot-preview-side { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.robot-preview-title { font-size: 12px; font-weight: 600; color: var(--text2); }
.robot-preview-tabs { flex-wrap: wrap; margin-bottom: 0; }
.robot-preview-tabs .tab { padding: 5px 10px; font-size: 12px; }
.robot-preview-hint { margin: 0; font-size: 11px; color: var(--text3); }
@media (max-width: 760px) { .theme-demo-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 600px) { .settings { padding: 0; } .theme-colors { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; } .theme-actions { flex-wrap: wrap; } .robot-preview { flex-direction: column; align-items: stretch; } .robot-preview-stage { width: 150px; margin: 0 auto; } }
@media (max-width: 440px) { .theme-demo-grid { grid-template-columns: 1fr; } }

.texture-categories { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:16px; }
.glass-glow-control { display:flex; align-items:center; flex-wrap:wrap; gap:12px; margin:0 0 18px; color:var(--text2); font-size:12px; }
.glass-glow-control input { width:200px; max-width:100%; accent-color:var(--primary); cursor:pointer; }
.glass-glow-control output { min-width:36px; font-variant-numeric:tabular-nums; }
.glass-glow-control small { color:var(--text3); }
.texture-categories button { border:1px solid var(--border); border-radius:20px; padding:5px 12px; background:var(--surface); color:var(--text2); cursor:pointer; font:inherit; font-size:12px; }
.texture-categories button[aria-pressed="true"] { background:var(--primary-light); border-color:var(--primary); color:var(--text); }
.texture-categories button:focus-visible { outline:2px solid var(--primary); outline-offset:2px; }
.pair-color-field select { max-width:100%; padding:8px; background:var(--surface); color:var(--text); border:1px solid var(--border); border-radius:6px; }
.theme-demo-button:hover { background-color:var(--theme-button-hover-background, var(--primary-hover)); background-image:var(--theme-gradient-hover); }
.theme-actions { display:flex; gap:12px; margin-top:12px; align-items:center; }
.theme-hint { color:var(--text3); font-size:12px; }
.theme-demo-button { background-color:var(--theme-button-background, var(--primary)); background-image:var(--theme-gradient); border:1px solid var(--theme-button-border, transparent); box-shadow:var(--theme-button-shadow, none); backdrop-filter:var(--theme-backdrop, none); }
</style>
<style>
:root[data-color-theme=glass] body .settings .theme-switchers :is(.theme-group-tabs, .appearance-options) {
  background-color: color-mix(in srgb, var(--primary) 7%, var(--glass-search-background)) !important;
  border: 1px solid color-mix(in srgb, var(--primary) 22%, var(--border)) !important;
  box-shadow: inset 0 1px 2px color-mix(in srgb, var(--text) 7%, transparent);
}
:root[data-color-theme=glass] body .settings .theme-switchers :is(.theme-group-tab, .appearance-option) {
  box-sizing: border-box;
  min-height: 38px;
  border: 1px solid transparent;
}
:root[data-color-theme=glass] body .settings .theme-switchers :is(.theme-group-tab, .appearance-option):hover:not(.active) {
  background: color-mix(in srgb, var(--primary) 8%, var(--surface));
  color: var(--text);
}
:root[data-color-theme=glass] body .settings .theme-switchers :is(.theme-group-tab.active, .appearance-option.active) {
  background: color-mix(in srgb, var(--primary) 16%, var(--surface)) !important;
  color: var(--navigation-color) !important;
  border-color: color-mix(in srgb, var(--primary) 55%, var(--border)) !important;
  box-shadow: inset 0 1px 0 color-mix(in srgb, #fff 55%, transparent), 0 1px 5px color-mix(in srgb, var(--primary) 14%, transparent);
  font-weight: 700;
}
:root[data-color-theme=glass] body .settings .theme-demo-field {
  background-color: var(--glass-search-background);
  border-color: var(--glass-field-border);
  backdrop-filter: var(--glass-control-backdrop);
  -webkit-backdrop-filter: var(--glass-control-backdrop);
}
:root[data-color-theme=glass][data-glass-finish=clear] body .settings .theme-demo-field {
  background-color: var(--glass-panel-background);
  background-image: var(--glass-panel-gradient);
}
</style>
