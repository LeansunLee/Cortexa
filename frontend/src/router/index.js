import { createRouter, createWebHistory } from 'vue-router'

import { auth, can, canAdmin, refreshAuth } from '../auth'
import { APP_BASE } from '../basePath'
const routes = [
  { path: "/model-usage", component: () => import("../views/ModelUsage.vue"), meta: { superadmin: true } },
  { path: '/personalization', name: 'Personalization', component: () => import('../views/Personalization.vue') },
  { path: "/projects", component: () => import("../views/Projects.vue") },
  { path: "/projects/:id", component: () => import("../views/Projects.vue") },
  { path: "/works", component: () => import("../views/Works.vue") },
  { path: "/works/:id", component: () => import("../views/Works.vue") },
  { path: "/automations", component: () => import("../views/Automations.vue") },
  { path: '/login', component: () => import('../views/Login.vue') },
  { path: '/dms-sso', component: () => import('../views/DmsSso.vue') },
  { path: '/change-password', component: () => import('../views/Login.vue') },
  { path: '/my-agents', component: () => import('../views/MyAgents.vue'), meta: { permission: 'agent.use' } },
  { path: '/agent-operations/:agentId', name: 'AgentOperations', component: () => import('../views/AgentOperations.vue'), meta: { permission: 'agent.operate' } },
  { path: '/access', component: () => import('../views/AccessAdmin.vue'), meta: { admin: true } },
  {
    path: '/',
    name: 'Dashboard',
    component: () => import('../views/Dashboard.vue')
  },
  {
    path: '/settings',
    name: 'Settings',
    meta: { permission: 'config.manage' },
    component: () => import('../views/Settings.vue')
  },
  {
    path: '/chat',
    name: 'Chat',
    meta: { permission: 'agent.use' },
    component: () => import('../views/Chat.vue')
  },
  {
    path: '/agents',
    name: 'Agents',
    meta: { permission: 'agent.read' },
    component: () => import('../views/Agents.vue')
  },
  {
    path: '/knowledge',
    name: 'Knowledge',
    meta: { anyPermissions: ['knowledge.manage', 'knowledge.use'] },
    component: () => import('../views/KnowledgeBases.vue')
  },
  {
    path: '/data-sources',
    name: 'DataSources',
    meta: { permission: 'data.manage' },
    component: () => import('../views/DataSources.vue')
  },
  { path: '/plugins', component: () => import('../views/Plugins.vue') },
  { path: '/plugins/:slug', component: () => import('../views/Plugins.vue') },
  {
    path: '/tools',
    name: 'Tools',
    meta: { permission: 'tools.manage' },
    component: () => import('../views/Tools.vue')
  },
  {
    path: '/skills',
    name: 'Skills',
    meta: { permission: 'agent.read' },
    component: () => import('../views/Skills.vue')
  },
  {
    path: '/workspaces',
    name: 'Workspaces',
    component: () => import('../views/Workspaces.vue')
  }
]

const router = createRouter({
  history: createWebHistory(APP_BASE || undefined),
  routes
})

router.beforeEach(async to => {
  // DMS 外部系统 iframe 会把登录 token 拼在 hash 里（host + '#/path?token=...'）。
  // 先处理它：避免白跑一次 /auth/me 401，也保证每次从 DMS 进入都以 DMS 当前
  // 身份为准（同一台电脑换人登录 DMS 时不会沿用上一个人的会话）。
  if (to.path !== '/dms-sso') {
    const hash = window.location.hash || ''
    const mark = hash.indexOf('?')
    if (mark >= 0) {
      const token = new URLSearchParams(hash.slice(mark + 1)).get('token')
      if (token) return { path: '/dms-sso', query: { token } }
    }
  }
  if (!auth.loaded) await refreshAuth()
  if (!auth.user) return ['/login', '/dms-sso'].includes(to.path) ? true : '/login'
  if (auth.user.must_change_password && to.path !== '/change-password') return '/change-password'
  if (to.path === '/login') return '/'
  if (to.meta.permission && !can(to.meta.permission)) return '/'
  if (to.meta.anyPermissions && !to.meta.anyPermissions.some(permission => can(permission))) return '/'
  if (to.meta.superadmin && !auth.user?.is_superadmin) return '/'
  if (to.meta.admin && !canAdmin()) return '/'
})

// A deploy replaces the hashed build chunks; a long-lived tab still holds the
// old URLs, so its first lazy navigation fails. Reload once to pick up the new
// build instead of leaving the click silently dead (sessionStorage guards
// against reload loops when the failure is not version drift).
router.onError((error, to) => {
  const message = String(error?.message || error)
  if (!/dynamically imported module|error loading dynamically|Failed to fetch/.test(message)) return
  const key = 'spa-chunk-reload:' + (to?.fullPath || '/')
  try {
    if (sessionStorage.getItem(key)) return
    sessionStorage.setItem(key, '1')
  } catch { /* private mode: reload anyway */ }
  window.location.assign(to?.fullPath || '/')
})
export default router
