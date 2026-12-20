import { createRouter, createWebHistory } from 'vue-router'

import { useAuthStore } from '@/stores/auth'
import { PERMISSIONS } from '@/constants'

const routes = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { public: true, title: '登录' },
  },
  {
    path: '/',
    component: () => import('@/layouts/DefaultLayout.vue'),
    redirect: '/dashboard',
    children: [
      {
        path: 'live',
        name: 'live',
        component: () => import('@/views/LiveRoomView.vue'),
        meta: { title: '直播间盯盘', permission: PERMISSIONS.DASHBOARD_VIEW },
      },
      {
        path: 'dashboard',
        name: 'dashboard',
        component: () => import('@/views/DashboardView.vue'),
        meta: { title: '经营分析', permission: PERMISSIONS.DASHBOARD_VIEW },
      },
      {
        path: 'materials',
        name: 'materials',
        component: () => import('@/views/MaterialLibraryView.vue'),
        meta: { title: '素材库', permission: PERMISSIONS.DASHBOARD_VIEW },
      },
      {
        path: 'products',
        name: 'products',
        component: () => import('@/views/ProductLibraryView.vue'),
        meta: { title: '商品库', permission: PERMISSIONS.DASHBOARD_VIEW },
      },
      {
        path: 'brands',
        name: 'brands',
        component: () => import('@/views/BrandsView.vue'),
        meta: { title: '品牌管理', permission: PERMISSIONS.BRANDS_VIEW },
      },
      {
        path: 'brands/:brandId',
        name: 'brand-detail',
        component: () => import('@/views/BrandDetailView.vue'),
        meta: { title: '品牌详情', permission: PERMISSIONS.BRANDS_VIEW },
      },
      {
        path: 'hosts',
        name: 'hosts',
        component: () => import('@/views/HostsView.vue'),
        meta: { title: '主播信息库', permission: PERMISSIONS.LIVE_VIEW },
      },
      {
        path: 'batch',
        name: 'batch',
        component: () => import('@/views/BatchView.vue'),
        meta: { title: '批量调控', permission: PERMISSIONS.BATCH_PREVIEW },
      },
      {
        path: 'audit',
        name: 'audit',
        component: () => import('@/views/AuditView.vue'),
        meta: { title: '操作审计', permission: PERMISSIONS.AUDIT_VIEW },
      },
      {
        path: 'users',
        name: 'users',
        component: () => import('@/views/UsersView.vue'),
        meta: { title: '员工管理', permission: PERMISSIONS.USER_MANAGE },
      },
    ],
  },
  {
    path: '/403',
    name: 'forbidden',
    component: () => import('@/views/ForbiddenView.vue'),
    meta: { public: true, title: '无访问权限' },
  },
  { path: '/:pathMatch(.*)*', redirect: '/dashboard' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (to.meta.public) {
    if (to.name === 'login' && auth.isLoggedIn) return { name: 'dashboard' }
    return true
  }
  if (!auth.isLoggedIn) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (!auth.user) {
    try {
      await auth.loadMe()
    } catch (error) {
      auth.logout()
      return { name: 'login' }
    }
  }
  if (to.meta.permission && !auth.can(to.meta.permission)) {
    // 只对默认落地页做重定向，避免角色没有 dashboard:view 时一登录就 403
    if (to.name === 'dashboard' && auth.landingPath !== '/403') {
      return { path: auth.landingPath }
    }
    return { name: 'forbidden' }
  }
  return true
})

export default router
