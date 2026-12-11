import { defineStore } from 'pinia'

import { fetchAdvertiserBalances, fetchAdvertisers } from '@/api/modules/ops'

const STORAGE_KEY = 'qc_ops_account'

export const useAccountStore = defineStore('account', {
  state: () => ({
    accounts: [],
    currentAccountId: localStorage.getItem(STORAGE_KEY) || 'all',
    loading: false,
  }),
  getters: {
    authorizedAccounts: (state) =>
      state.accounts.filter((item) => item.authStatus === 'authorized'),
    pendingAccounts: (state) => state.accounts.filter((item) => item.authStatus === 'pending'),
    currentAccount: (state) =>
      state.accounts.find((item) => item.advertiserId === state.currentAccountId) || null,
    isAll: (state) => state.currentAccountId === 'all',
    currentLabel() {
      if (this.isAll) return '全部账户'
      return this.currentAccount?.name || '全部账户'
    },
  },
  actions: {
    async loadAccounts() {
      this.loading = true
      try {
        this.accounts = await fetchAdvertisers()
        const exists = this.accounts.some(
          (item) => item.advertiserId === this.currentAccountId,
        )
        if (!exists && this.currentAccountId !== 'all') {
          this.setAccount('all')
        }
      } finally {
        this.loading = false
      }
    },
    setAccount(advertiserId) {
      this.currentAccountId = advertiserId
      localStorage.setItem(STORAGE_KEY, advertiserId)
    },
    // 只就地更新余额字段：不重新拉整页数据，也不重置当前选中账户
    async refreshBalances() {
      try {
        const list = await fetchAdvertiserBalances()
        const balanceMap = new Map(list.map((item) => [String(item.advertiserId), item]))
        this.accounts = this.accounts.map((account) => {
          const latest = balanceMap.get(String(account.advertiserId))
          if (!latest) return account
          return {
            ...account,
            balance: latest.balance,
            balanceError: latest.balanceError || '',
          }
        })
      } catch (err) {
        // 静默失败：保留上次余额，等下一轮轮询
      }
    },
  },
})
