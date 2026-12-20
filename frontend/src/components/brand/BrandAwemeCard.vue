<template>
  <article class="aweme-card">
    <header class="aweme-card__head">
      <img v-if="aweme.avatarUrl" :src="aweme.avatarUrl" class="aweme-card__avatar" alt="" />
      <span v-else class="aweme-card__avatar aweme-card__avatar--text">
        {{ initialOf(nickname) }}
      </span>
      <div class="aweme-card__ident">
        <div class="aweme-card__name">{{ nickname }}</div>
        <div class="aweme-card__id mono muted">aweme_id {{ aweme.awemeId || '— 不可用' }}</div>
      </div>
      <el-button
        v-if="canManage"
        link
        type="danger"
        size="small"
        class="aweme-card__unbind"
        @click="emit('unbind-aweme', aweme)"
      >
        解绑抖音号
      </el-button>
    </header>

    <div class="aweme-card__section">
      <div class="aweme-card__section-head">
        <span class="tag-soft">关联千川账号 {{ qianchuans.length }}</span>
        <span class="muted aweme-card__readonly">只读</span>
      </div>
      <div v-if="qianchuans.length" class="aweme-card__accounts">
        <div
          v-for="account in qianchuans"
          :key="qcId(account)"
          class="aweme-card__account"
        >
          <QcUnavailable
            v-if="account.visible === false"
            kind="permission"
            reason="该千川账号不在你的数据范围内"
          />
          <span v-else class="aweme-card__account-name">{{ qcName(account) || '— 不可用' }}</span>
          <span class="mono muted">{{ qcId(account) }}</span>
          <StatusLight v-if="account.authStatus === 'authorized'" tone="ok" label="已授权" />
          <StatusLight
            v-else-if="account.authStatus === 'pending'"
            tone="off"
            label="无接口权限"
          />
        </div>
      </div>
      <p v-else class="aweme-card__empty-text">
        未关联千川账号。千川账户由账户列表按 aweme_id 关联，本页只读展示。
      </p>
    </div>
  </article>
</template>

<script setup>
import { computed } from 'vue'

import QcUnavailable from '@/components/common/QcUnavailable.vue'
import StatusLight from '@/components/common/StatusLight.vue'

const props = defineProps({
  // 抖音号卡片：{ awemeId, nickname, avatarUrl, qianchuanAccounts[] }
  aweme: { type: Object, required: true },
  canManage: { type: Boolean, default: false },
})
const emit = defineEmits(['unbind-aweme'])

const nickname = computed(
  () => props.aweme.nickname || props.aweme.name || `抖音号 ${props.aweme.awemeId}`,
)
// 后端新字段 advertisers[] 优先，兼容旧的 qianchuanAccounts[]
const qianchuans = computed(() => props.aweme.advertisers || props.aweme.qianchuanAccounts || [])
const qcId = (account) => account.advertiserId ?? account.advertiser_id ?? account.id ?? ''
const qcName = (account) =>
  account.advertiserName ?? account.advertiser_name ?? account.name ?? ''

const initialOf = (text) => (text ? String(text).trim().slice(0, 1).toUpperCase() : '抖')
</script>

<style scoped>
.aweme-card {
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-card);
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.aweme-card__head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--qc-line);
  background: var(--qc-inset);
}

.aweme-card__avatar {
  width: 34px;
  height: 34px;
  border: 1px solid var(--qc-line-strong);
  border-radius: 50%;
  object-fit: cover;
  flex: none;
}

.aweme-card__avatar--text {
  display: grid;
  place-items: center;
  background: var(--qc-card);
  color: var(--qc-ink-2);
  font-size: 13px;
  font-weight: 700;
}

.aweme-card__ident {
  flex: 1;
  min-width: 0;
  line-height: 1.35;
}

.aweme-card__name {
  font-size: 13px;
  font-weight: 700;
  color: var(--qc-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.aweme-card__id {
  margin-top: 1px;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.aweme-card__unbind {
  flex: none;
}

.aweme-card__section {
  padding: 9px 12px;
}

.aweme-card__section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.aweme-card__readonly {
  font-size: 11px;
}

.aweme-card__accounts {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.aweme-card__account {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.aweme-card__account-name {
  font-size: 12.5px;
  color: var(--qc-ink);
}

.aweme-card__empty-text {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}
</style>
