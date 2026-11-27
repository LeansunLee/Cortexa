import { createApp } from 'vue'
import App from './App.vue'
import AppIcon from './components/AppIcon.vue'
import PageHeader from './components/PageHeader.vue'
import SearchSelect from './components/SearchSelect.vue'
import router from './router'
import './styles/components.css'
import './styles/theme-controls.css'
import { readTheme, applyTheme } from './utils/theme'
import { readAppearance, applyAppearance, watchSystemAppearance } from './utils/appearance'

// Restore color and appearance before rendering to avoid a light-mode flash.
applyTheme(readTheme())
applyAppearance(readAppearance())
watchSystemAppearance()

const app = createApp(App)
app.component('AppIcon', AppIcon)
app.component('PageHeader', PageHeader)
app.component('SearchSelect', SearchSelect)

// 部署会替换 dist 里的哈希文件名；停留在旧页面的用户懒加载 chunk 会 404，
// 表现为路由切换报错/白屏。检测到 chunk 加载失败时自动刷新一次拿新版本。
const CHUNK_ERROR = /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|ChunkLoadError/i
function recoverFromChunkError(message) {
  if (!CHUNK_ERROR.test(String(message || ''))) return
  const last = Number(sessionStorage.getItem('cortexa-chunk-reload') || 0)
  if (Date.now() - last < 30000) return  // 防刷新死循环
  sessionStorage.setItem('cortexa-chunk-reload', String(Date.now()))
  window.location.reload()
}
window.addEventListener('vite:preloadError', event => {
  event.preventDefault()
  recoverFromChunkError('Failed to fetch dynamically imported module')
})
router.onError(error => recoverFromChunkError(error?.message))

app.use(router)
app.mount('#app')
