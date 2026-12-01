import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const APP_BASE = process.env.VITE_APP_BASE || ''

// 防呆：Git Bash(MSYS) 会把 VITE_APP_BASE=/cortexa 篡改成
// C:/Program Files/Git/cortexa，产物引用错误路径导致线上白屏。
// 子路径构建请用 PowerShell/cmd：$env:VITE_APP_BASE="/cortexa"; npm run build
if (APP_BASE && (!APP_BASE.startsWith('/') || /[\s:]/.test(APP_BASE))) {
  throw new Error(
    `VITE_APP_BASE 无效："${APP_BASE}"（需以 / 开头且不含空格/冒号）。` +
    'Git Bash 下改用 PowerShell 设置该变量，或 MSYS_NO_PATHCONV=1。'
  )
}

export default defineConfig({
  plugins: [vue()],
  base: APP_BASE ? `${APP_BASE}/static/dist/` : '/static/dist/',
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true
      }
    }
  },
  build: {
    outDir: '../src/cortexa/web/static/dist',
    emptyOutDir: true,
    // The default CSS minifier drops standard backdrop-filter from glass themes.
    cssMinify: false
  }
})
