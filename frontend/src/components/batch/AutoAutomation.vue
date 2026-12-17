<template>
  <section class="panel auto-rules">
    <div class="panel__body auto-rules__body">
      <div class="scenario-switch" role="tablist" aria-label="自动调控板块">
        <button
          v-for="item in SCENARIOS"
          :key="item.scenario"
          type="button"
          role="tab"
          class="scenario-switch__item"
          :class="{ 'is-active': activeSlice === item.scenario }"
          :aria-selected="activeSlice === item.scenario"
          @click="activeSlice = item.scenario"
        >
          {{ item.title }}
        </button>
        <button
          type="button"
          role="tab"
          class="scenario-switch__item"
          :class="{ 'is-active': activeSlice === 'BIG_EVENT' }"
          :aria-selected="activeSlice === 'BIG_EVENT'"
          @click="activeSlice = 'BIG_EVENT'"
        >
          大场活动窗口
        </button>
      </div>

      <ScenarioBlock
        v-if="activeSlice === 'NEW_MATERIAL'"
        scenario="NEW_MATERIAL"
        :sandbox="sandbox"
        :advertiser-id="advertiserId"
      />
      <ScenarioBlock
        v-else-if="activeSlice === 'SESSION_START'"
        scenario="SESSION_START"
        :sandbox="sandbox"
        :advertiser-id="advertiserId"
      />
      <ScenarioBlock
        v-else-if="activeSlice === 'STOP_SESSION_LOW_ROI'"
        scenario="STOP_SESSION_LOW_ROI"
        :sandbox="sandbox"
        :advertiser-id="advertiserId"
      />
      <div v-else class="auto-rules__card auto-rules__card--events">
        <div class="auto-rules__placeholder">
          规则配置暂未开放，当前只有窗口管理；窗口按自然日生效（含起止日）。
        </div>
        <BigEventWindows />
      </div>
    </div>
  </section>
</template>

<script setup>
import { ref } from 'vue'

import BigEventWindows from '@/components/batch/BigEventWindows.vue'
import ScenarioBlock from '@/components/batch/ScenarioBlock.vue'

defineProps({
  sandbox: { type: Boolean, default: true },
  advertiserId: { type: String, default: '' },
})

const SCENARIOS = [
  {
    scenario: 'NEW_MATERIAL',
    title: '新素材自动追投',
    note: '素材 add 成功后按本场 ROI 判定是否追投',
  },
  {
    scenario: 'SESSION_START',
    title: '刚开播存量素材追投',
    note: '开播后按近 3 天素材表现筛选存量素材，本场只判定一次',
  },
  {
    scenario: 'STOP_SESSION_LOW_ROI',
    title: '自动停投',
    note: '超过起判时长判第一次，之后每 30 分钟判一次；命中后无成交任务结束、有成交任务暂停',
  },
]

// 四个板块切片切换，同一时刻只渲染当前板块；账户统一由批量调控页外层店铺选择提供
const activeSlice = ref('NEW_MATERIAL')
</script>

<style scoped>
.auto-rules__body {
  display: grid;
  gap: 14px;
}

/* 板块切片：同一行、等宽、不换行 */
.scenario-switch {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  padding: 4px;
  border: 1px solid var(--qc-line);
  border-radius: 10px;
  background: #f8fafc;
}

.scenario-switch__item {
  flex: 1 1 0;
  min-width: 0;
  padding: 8px 12px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--qc-ink-2);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.scenario-switch__item:hover {
  background: #fff;
  color: var(--qc-ink-1);
}

.scenario-switch__item.is-active {
  border-color: var(--qc-primary);
  background: #fff;
  color: var(--qc-primary);
  font-weight: 700;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
}

.auto-rules__card {
  min-width: 0;
  padding: 16px 18px;
  border: 1px solid var(--qc-line);
  border-radius: 12px;
  background: #fff;
}

.auto-rules__card--events :deep(.big-event) {
  min-width: 0;
}

.auto-rules__card--events :deep(.big-event__toolbar) {
  flex-wrap: wrap;
}

.auto-rules__placeholder {
  margin: 10px 0 14px;
  padding: 10px 12px;
  border: 1px dashed var(--qc-line);
  border-radius: 8px;
  font-size: 12px;
  color: var(--qc-ink-3);
  background: #f8fafc;
}
</style>
