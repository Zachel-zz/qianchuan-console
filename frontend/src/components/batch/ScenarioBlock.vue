<template>
  <div class="scenario">
    <div class="scenario__account">
      <span class="muted scenario__label">规则账户：{{ accountLabel }}</span>
      <el-tag :type="sourceTag.type" size="small" effect="plain">{{ sourceTag.label }}</el-tag>
    </div>

    <el-tabs v-model="tab">
      <el-tab-pane label="匹配规则" name="rules">
        <ScenarioSettings :scenario="scenario" :advertiser-id="advertiserId" @meta="onMeta" />
      </el-tab-pane>
      <el-tab-pane label="判定流水" name="events" lazy>
        <ScenarioEvents :scenario="scenario" :advertiser-id="advertiserId" :sandbox="sandbox" />
      </el-tab-pane>
      <el-tab-pane label="调控日志" name="logs" lazy>
        <ScenarioLogs :scenario="scenario" :advertiser-id="advertiserId" />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'

import { useAccountStore } from '@/stores/account'
import ScenarioEvents from '@/components/batch/ScenarioEvents.vue'
import ScenarioLogs from '@/components/batch/ScenarioLogs.vue'
import ScenarioSettings from '@/components/batch/ScenarioSettings.vue'

const props = defineProps({
  scenario: { type: String, required: true },
  advertiserId: { type: String, default: '' },
  sandbox: { type: Boolean, default: true },
})

const emit = defineEmits(['meta'])

const accountStore = useAccountStore()

const advertiserId = computed(() => props.advertiserId || '')
const tab = ref('rules')
const source = ref('global_default')

const accountLabel = computed(() => {
  if (!props.advertiserId) return '全局默认（全账户）'
  const hit = (accountStore.authorizedAccounts || []).find(
    (item) => item.advertiserId === props.advertiserId,
  )
  return hit?.name || props.advertiserId
})

// account=账户自己的配置；custom=用改过的全局配置；global_default=全局出厂值
const sourceTag = computed(() => {
  if (source.value === 'account') return { label: '账户自定义', type: 'success' }
  if (source.value === 'custom') return { label: '全局默认 · 已修改', type: 'warning' }
  return { label: '全局默认', type: 'info' }
})

const onMeta = (meta) => {
  source.value = meta.source || 'global_default'
}
</script>

<style scoped>
.scenario {
  padding: 16px 18px;
  border: 1px solid var(--qc-line);
  border-radius: 12px;
  background: #fff;
  /** 供内部规则表单按卡片宽度做响应式降级 */
  container: scenario / inline-size;
}

.scenario + .scenario {
  margin-top: 14px;
}

.scenario__account {
  display: flex;
  align-items: center;
  gap: 8px;
}

.scenario__label {
  font-size: 12px;
}

.scenario :deep(.el-tabs__header) {
  margin: 8px 0 12px;
}
</style>
