import { createRouter, createWebHistory } from 'vue-router'
import { hasScope, landingRoute } from '../utils/permissions'
import { getToken, getUser } from '../utils/session'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/chat' },
    {
      path: '/login',
      name: 'login',
      component: () => import('../views/LoginView.vue'),
      meta: { title: '登录', public: true },
    },
    {
      path: '/chat',
      name: 'chat',
      component: () => import('../views/ChatView.vue'),
      meta: { title: '智能问答' },
    },
    {
      path: '/history',
      name: 'history',
      component: () => import('../views/HistoryView.vue'),
      meta: { title: '会话历史' },
    },
    {
      path: '/notices',
      name: 'notices',
      component: () => import('../views/NoticesView.vue'),
      meta: { title: '校园公告' },
    },
    {
      path: '/services',
      name: 'services',
      component: () => import('../views/ServicesView.vue'),
      meta: { title: '校园服务' },
    },
    {
      path: '/documents',
      name: 'documents',
      component: () => import('../views/DocumentsView.vue'),
      meta: { title: '文档管理' },
    },
    {
      path: '/admin/users',
      name: 'admin-users',
      component: () => import('../views/UserAdminView.vue'),
      // 仅管理员：菜单不显示 + 守卫拦截手输 URL
      meta: { title: '用户管理', requiresAdmin: true },
    },
    {
      path: '/admin/dashboard',
      name: 'admin-dashboard',
      component: () => import('../views/DashboardView.vue'),
      meta: { title: '运营看板', requiresAdmin: true },
    },
    {
      path: '/admin/tickets',
      name: 'admin-tickets',
      component: () => import('../views/TicketAdminView.vue'),
      // 管理员或带 ticket 业务域的 staff 可进；看板/反馈暂保持仅管理员
      meta: { title: '工单处理', requiresScope: 'ticket' },
    },
    {
      path: '/admin/feedback',
      name: 'admin-feedback',
      component: () => import('../views/FeedbackAdminView.vue'),
      meta: { title: '反馈工作台', requiresAdmin: true },
    },
    {
      path: '/admin/online-users',
      name: 'admin-online-users',
      component: () => import('../views/OnlineUsersView.vue'),
      meta: { title: '在线用户', requiresAdmin: true },
    },
    {
      path: '/about',
      name: 'about',
      component: () => import('../views/AboutView.vue'),
      meta: { title: '关于与状态' },
    },
  ],
})

router.beforeEach((to) => {
  const user = getUser()
  const loggedIn = !!getToken()
  if (to.meta.public) {
    if (loggedIn && to.path === '/login') return landingRoute(user)
    return true
  }
  if (!loggedIn) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  const deniedAdmin = !!to.meta.requiresAdmin && user?.role !== 'admin'
  const deniedScope =
    !!to.meta.requiresScope && !hasScope(user, String(to.meta.requiresScope))
  if (deniedAdmin || deniedScope) {
    // 权限不足时回落到该角色默认落地页（staff 回自己域的首个可用页面）
    return landingRoute(user)
  }
  return true
})

router.afterEach((to) => {
  document.title = `${to.meta.title || '校园服务智能问答'} · 校园服务智能问答系统`
})

export default router
