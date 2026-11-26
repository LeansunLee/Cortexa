import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const APP_BASE = process.env.VITE_APP_BASE || ''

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
