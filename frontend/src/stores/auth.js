import { defineStore } from 'pinia'

import { fetchMe, login as loginApi } from '@/api/modules/auth'
import { tokenStorage } from '@/api/request'

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: tokenStorage.get(),
    user: null,
    loading: false,
  }),
  getters: {
    permissions: (state) => state.user?.permissions || [],
    isLoggedIn: (state) => Boolean(state.token),
    isAdmin: (state) => state.user?.roleCode === 'admin',
    can: (state) => (code) => (state.user?.permissions || []).includes(code),
    landingPath: (state) => {
      const perms = state.user?.permissions || []
      const candidates = [
        ['dashboard:view', '/dashboard'],
        ['batch:preview', '/batch'],
        ['audit:view', '/audit'],
        ['user:manage', '/users'],
      ]
      const hit = candidates.find(([code]) => perms.includes(code))
      return hit ? hit[1] : '/403'
    },
  },
  actions: {
    async login(payload) {
      this.loading = true
      try {
        const data = await loginApi(payload)
        this.token = data.token
        this.user = data.user
        tokenStorage.set(data.token)
        return data.user
      } finally {
        this.loading = false
      }
    },
    async loadMe() {
      if (!this.token) return null
      this.user = await fetchMe()
      return this.user
    },
    logout() {
      this.token = ''
      this.user = null
      tokenStorage.clear()
    },
  },
})
