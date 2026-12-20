<template>
  <article class="matrix-card">
    <header class="matrix-card__head">
      <div class="matrix-card__title">
        <span class="matrix-card__name">{{ displayName }}</span>
        <el-tag v-if="matrix.status && matrix.status !== 'active'" type="info" effect="plain" round size="small">
          {{ matrix.status === 'disabled' ? '已停用' : '已归档' }}
        </el-tag>
      </div>
      <div class="matrix-card__sub">
        <span v-if="awemeId" class="mono muted">抖音号 {{ awemeId }}</span>
        <span v-else class="matrix-card__warn">
          <el-icon><WarningFilled /></el-icon>
          抖音号未填
        </span>
      </div>
    </header>

    <div class="matrix-card__slot">
      <div class="matrix-card__slot-head">
        <span class="tag-soft">抖店账号 {{ shops.length }}</span>
        <el-button v-if="canManage" link type="primary" size="small" @click="emit('bind-account', 'doudian')">
          + 绑定
        </el-button>
      </div>
      <div v-if="shops.length" class="matrix-card__rows">
        <div v-for="account in shops" :key="account.id || account.externalId" class="matrix-card__row">
          <div class="matrix-card__row-main">
            <span class="matrix-card__row-name">{{ accountName(account) }}</span>
            <span class="mono muted">{{ account.shopId || account.externalId || '店铺ID未填' }}</span>
          </div>
          <el-button
            v-if="canManage"
            link
            type="danger"
            size="small"
            @click="emit('unbind-account', account)"
          >
            移出
          </el-button>
        </div>
      </div>
      <div v-else class="matrix-card__empty">
        <span class="muted">未绑定抖店账号</span>
        <el-button v-if="canManage" link type="primary" size="small" @click="emit('bind-account', 'doudian')">
          去绑定
        </el-button>
      </div>
    </div>

    <div class="matrix-card__slot">
      <div class="matrix-card__slot-head">
        <span class="tag-soft">千川账号 {{ qianchuans.length }}</span>
        <el-button v-if="canManage" link type="primary" size="small" @click="emit('bind-account', 'qianchuan')">
          + 绑定
        </el-button>
      </div>
      <div v-if="qianchuans.length" class="matrix-card__rows">
        <div
          v-for="account in qianchuans"
          :key="account.id || account.externalId"
          class="matrix-card__row"
        >
          <div class="matrix-card__row-main">
            <QcUnavailable
              v-if="account.visible === false"
              kind="permission"
              reason="该千川账号不在你的数据范围内"
            />
            <span v-else class="matrix-card__row-name">{{ accountName(account) }}</span>
            <span class="mono muted">{{ account.advertiserId || account.externalId }}</span>
            <StatusLight
              v-if="account.authStatus === 'authorized'"
              tone="ok"
              label="已授权"
            />
            <StatusLight
              v-else-if="account.authStatus === 'pending'"
              tone="off"
              label="无接口权限"
            />
          </div>
          <el-button
            v-if="canManage"
            link
            type="danger"
            size="small"
            @click="emit('unbind-account', account)"
          >
            移出
          </el-button>
        </div>
      </div>
      <div v-else class="matrix-card__empty">
        <span class="muted">未绑定千川账号</span>
        <el-button v-if="canManage" link type="primary" size="small" @click="emit('bind-account', 'qianchuan')">
          去绑定
        </el-button>
      </div>
    </div>

    <div class="matrix-card__slot">
      <div class="matrix-card__slot-head">
        <span class="tag-soft">主播 {{ hosts.length }}</span>
        <el-button v-if="canManage" link type="primary" size="small" @click="emit('bind-host')">
          + 绑定
        </el-button>
      </div>
      <div v-if="hosts.length" class="matrix-card__hosts">
        <div
          v-for="host in visibleHosts"
          :key="host.hostId"
          class="matrix-card__host"
        >
          <span class="matrix-card__row-name">{{ host.name || host.hostId }}</span>
          <span v-if="host.isPrimary" class="tag-soft">主</span>
          <span v-if="host.status === 'ended'" class="muted matrix-card__ended">已离岗</span>
          <span class="matrix-card__host-actions">
            <el-button
              v-if="canManage && !host.isPrimary"
              link
              type="primary"
              size="small"
              @click="emit('set-primary', host)"
            >
              设为主播
            </el-button>
            <el-button
              v-if="canManage"
              link
              type="danger"
              size="small"
              @click="emit('unbind-host', host)"
            >
              解绑
            </el-button>
          </span>
        </div>
        <span v-if="hosts.length > maxHosts" class="tag-soft">+{{ hosts.length - maxHosts }}</span>
      </div>
      <div v-else class="matrix-card__empty">
        <span class="muted">未绑定主播</span>
        <el-button v-if="canManage" link type="primary" size="small" @click="emit('bind-host')">
          去绑定
        </el-button>
      </div>
    </div>
  </article>
</template>

<script setup>
import { computed } from 'vue'

import QcUnavailable from '@/components/common/QcUnavailable.vue'
import StatusLight from '@/components/common/StatusLight.vue'

const props = defineProps({
  // 矩阵号卡片：{ id, displayName, awemeId, status, accounts[], hosts[] }
  matrix: { type: Object, required: true },
  canManage: { type: Boolean, default: false },
})
const emit = defineEmits(['bind-account', 'unbind-account', 'bind-host', 'unbind-host', 'set-primary'])

const maxHosts = 5

const displayName = computed(
  () => props.matrix.displayName || props.matrix.name || '未命名矩阵号',
)
const awemeId = computed(() => props.matrix.awemeId || props.matrix.externalId || '')
const accounts = computed(() => props.matrix.accounts || [])
const shops = computed(() => accounts.value.filter((item) => item.accountType === 'doudian'))
const qianchuans = computed(() => accounts.value.filter((item) => item.accountType === 'qianchuan'))
const hosts = computed(() => props.matrix.hosts || [])
const visibleHosts = computed(() => hosts.value.slice(0, maxHosts))

const accountName = (account) =>
  account.displayName || account.name || account.externalId || '— 不可用'
</script>

<style scoped>
.matrix-card {
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-card);
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.matrix-card__head {
  padding: 10px 12px;
  border-bottom: 1px solid var(--qc-line);
  background: var(--qc-inset);
}

.matrix-card__title {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.matrix-card__name {
  font-size: 13px;
  font-weight: 700;
  color: var(--qc-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.matrix-card__sub {
  margin-top: 2px;
  font-size: 11.5px;
}

.matrix-card__warn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--qc-warning);
  font-size: 11.5px;
}

.matrix-card__slot {
  padding: 9px 12px;
  border-bottom: 1px solid var(--qc-line);
}

.matrix-card__slot:last-child {
  border-bottom: none;
}

.matrix-card__slot-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.matrix-card__rows {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.matrix-card__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.matrix-card__row-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.matrix-card__row-name {
  font-size: 12.5px;
  color: var(--qc-ink);
}

.matrix-card__hosts {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.matrix-card__host {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
}

.matrix-card__host-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.matrix-card__ended {
  font-size: 11px;
}

.matrix-card__empty {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border: 1px dashed var(--qc-line-strong);
  border-radius: var(--qc-radius-sm);
  font-size: 11.5px;
}
</style>
