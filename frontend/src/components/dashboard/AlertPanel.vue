<template>
  <div class="alerts">
    <div v-if="!alerts.length" class="alerts__empty">
      <el-icon><CircleCheck /></el-icon>
      <span>当前范围暂无异常</span>
    </div>
    <ul v-else class="alerts__list">
      <li v-for="(item, index) in alerts" :key="`${item.type}-${item.advertiserId}-${index}`" class="alerts__item">
        <span class="alerts__dot" :class="`alerts__dot--${item.level}`"></span>
        <div class="alerts__body">
          <div class="alerts__head">
            <span class="alerts__title">{{ item.title }}</span>
            <span class="tag-soft">{{ meta(item.type).label }}</span>
          </div>
          <p class="alerts__detail">{{ item.advertiserName }} · {{ item.detail }}</p>
        </div>
      </li>
    </ul>
    <div v-if="alerts.length" class="alerts__legend">
      <span><i class="alerts__dot alerts__dot--danger"></i>立即处理</span>
      <span><i class="alerts__dot alerts__dot--warning"></i>需要关注</span>
      <span><i class="alerts__dot"></i>正常</span>
    </div>
  </div>
</template>

<script setup>
import { ALERT_META } from '@/constants'

defineProps({
  alerts: { type: Array, default: () => [] },
})

const meta = (type) => ALERT_META[type] || { label: type, type: 'info' }
</script>

<style scoped>
.alerts__list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 320px;
  overflow-y: auto;
}

.alerts__item {
  display: flex;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px dashed var(--qc-line);
}

.alerts__item:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.alerts__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-top: 7px;
  flex-shrink: 0;
  background: var(--qc-ink-3);
}

.alerts__dot--danger {
  background: var(--qc-danger);
  box-shadow: 0 0 0 3px rgba(179, 38, 30, 0.13);
}

.alerts__dot--warning {
  background: var(--qc-warning);
  box-shadow: 0 0 0 3px rgba(162, 98, 0, 0.13);
}

/* 图例：和状态灯同一套颜色含义，放在面板底部，新用户扫一眼就知道红黄灰各代表什么 */
.alerts__legend {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px solid var(--qc-line);
  font-size: 10.5px;
  color: var(--qc-ink-3);
}

.alerts__legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.alerts__legend .alerts__dot {
  margin-top: 0;
  width: 6px;
  height: 6px;
}

.alerts__body {
  min-width: 0;
  flex: 1;
}

.alerts__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.alerts__title {
  font-size: 13px;
  font-weight: 500;
}

.alerts__detail {
  margin: 3px 0 0;
  font-size: 11.5px;
  color: var(--qc-ink-3);
  line-height: 1.6;
}

.alerts__empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 120px;
  color: var(--qc-ink-3);
  font-size: 13px;
}
</style>
