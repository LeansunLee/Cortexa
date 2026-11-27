<template>
  <main class="sso-page">
    <section class="sso-card">
      <h1>Cortexa</h1>
      <template v-if="busy">
        <p class="muted">正在通过 DMS 登录…</p>
        <div class="spinner" aria-label="登录中"></div>
      </template>
      <template v-else>
        <p class="error" role="alert">{{ error }}</p>
        <p class="muted">请关闭本页面，从 DMS 系统菜单重新进入。</p>
      </template>
    </section>
  </main>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { auth, dmsExchange, refreshAuth } from '../auth'

const route = useRoute()
const router = useRouter()
const busy = ref(true)
const error = ref('')

// DMS 外部系统 iframe 的拼接规则（见 DMS chunk-2d21ee8b）：
//   src = host + '#' + dmsRoutePath + '?token=' + loginToken
// 即 token 落在 hash 里，而 hash 在 history 模式下不会被 vue-router 解析，
// 所以 query 和 hash 两条路径都要读。
function readToken() {
  const query = String(route.query.token || '').trim()
  if (query) return query
  const hash = window.location.hash || ''
  const mark = hash.indexOf('?')
  if (mark >= 0) {
    const fromHash = new URLSearchParams(hash.slice(mark + 1)).get('token')
    if (fromHash) return fromHash.trim()
  }
  return ''
}

onMounted(async () => {
  const token = readToken()
  if (!token) {
    error.value = '缺少 DMS 登录凭证。'
    busy.value = false
    return
  }
  try {
    await dmsExchange(token)
    // 凭证只允许出现一次：立即从地址栏清除，避免进入历史记录
    window.history.replaceState(null, '', window.location.pathname)
    if (!auth.user) await refreshAuth()
    if (!auth.user) {
      error.value = '登录状态未能建立。'
      busy.value = false
      return
    }
    await router.replace('/chat')
  } catch (e) {
    error.value = e?.response?.data?.detail || 'DMS 登录已失效。'
    busy.value = false
  }
})
</script>

<style scoped>
.sso-page {
  min-height: 100dvh;
  display: grid;
  place-items: center;
  padding: 24px;
}
.sso-card {
  width: min(380px, 100%);
  padding: 32px 28px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface-card);
  box-shadow: var(--shadow-card);
  text-align: center;
  display: grid;
  gap: 12px;
}
.sso-card h1 {
  margin: 0;
  font-size: 20px;
  letter-spacing: 0.06em;
}
.muted {
  margin: 0;
  color: var(--text2);
  font-size: 13px;
}
.error {
  margin: 0;
  color: var(--danger);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.spinner {
  width: 22px;
  height: 22px;
  margin: 4px auto 0;
  border: 2px solid var(--border);
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: sso-spin 0.8s linear infinite;
}
@keyframes sso-spin {
  to { transform: rotate(360deg); }
}
</style>
