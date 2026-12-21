import { createRouter, createWebHistory } from 'vue-router'

import { useAuthStore } from '@/stores/auth'
import { PERMISSIONS } from '@/constants'

// 路由组件加载函数单独成表：导航栏 hover / focus 时预热同一个函数，
// 点击时模块已在浏览器缓存里，不必等首次下载与编译，切页才不会有「点了没反应」的空档。
export const routeLoaders = {
  login: () => import('@/views/LoginView.vue'),
  layout: () => import('@/layouts/DefaultLayout.vue'),
  live: () => import('@/views/LiveRoomView.vue'),
  dashboard: () => import('@/views/DashboardView.vue'),
  materials: () => import('@/views/MaterialLibraryView.vue'),
  products: () => import('@/views/ProductLibraryView.vue'),
  brands: () => import('@/views/BrandsView.vue'),
  'brand-detail': () => import('@/views/BrandDetailView.vue'),
  hosts: () => import('@/views/HostsView.vue'),
  batch: () => import('@/views/BatchView.vue'),
  audit: () => import('@/views/AuditView.vue'),
  users: () => import('@/views/UsersView.vue'),
  forbidden: () => import('@/views/ForbiddenView.vue'),
}

/** 预热某个路由的组件模块；失败只是没预热到，点击时仍会正常加载。 */
export function preloadRoute(name) {
  const loader = routeLoaders[name]
  if (!loader) return
  loader().catch(() => {})
}

const routes = [
  {
    path: '/login',
    name: 'login',
    component: routeLoaders.login,
    meta: { public: true, title: '登录' },
  },
  {
    path: '/',
    component: routeLoaders.layout,
    redirect: '/dashboard',
    children: [
      {
        path: 'live',
        name: 'live',
        component: routeLoaders.live,
        meta: { title: '直播间盯盘', permission: PERMISSIONS.DASHBOARD_VIEW },
      },
      {
        path: 'dashboard',
        name: 'dashboard',
        component: routeLoaders.dashboard,
        meta: { title: '经营分析', permission: PERMISSIONS.DASHBOARD_VIEW },
      },
      {
        path: 'materials',
        name: 'materials',
        component: routeLoaders.materials,
        meta: { title: '素材库', permission: PERMISSIONS.DASHBOARD_VIEW },
      },
      {
        path: 'products',
        name: 'products',
        component: routeLoaders.products,
        meta: { title: '商品库', permission: PERMISSIONS.DASHBOARD_VIEW },
      },
      {
        path: 'brands',
        name: 'brands',
        component: routeLoaders.brands,
        meta: { title: '品牌管理', permission: PERMISSIONS.BRANDS_VIEW },
      },
      {
        path: 'brands/:brandId',
        name: 'brand-detail',
        component: routeLoaders['brand-detail'],
        meta: { title: '品牌详情', permission: PERMISSIONS.BRANDS_VIEW },
      },
      {
        path: 'hosts',
        name: 'hosts',
        component: routeLoaders.hosts,
        meta: { title: '主播信息库', permission: PERMISSIONS.LIVE_VIEW },
      },
      {
        path: 'batch',
        name: 'batch',
        component: routeLoaders.batch,
        meta: { title: '批量调控', permission: PERMISSIONS.BATCH_PREVIEW },
      },
      {
        path: 'audit',
        name: 'audit',
        component: routeLoaders.audit,
        meta: { title: '操作审计', permission: PERMISSIONS.AUDIT_VIEW },
      },
      {
        path: 'users',
        name: 'users',
        component: routeLoaders.users,
        meta: { title: '员工管理', permission: PERMISSIONS.USER_MANAGE },
      },
    ],
  },
  {
    path: '/403',
    name: 'forbidden',
    component: routeLoaders.forbidden,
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
