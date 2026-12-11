<template>
  <el-dialog
    :model-value="modelValue"
    :title="`一键调速 · ${planName || '直播主计划'}`"
    width="560px"
    append-to-body
    @update:model-value="(visible) => emit('update:modelValue', visible)"
  >
    <div class="speed">
      <div class="speed__plan">
        <div class="speed__plan-main">
          <span class="speed__plan-name">{{ planName || '当前直播主计划' }}</span>
          <span class="mono muted">{{ planId || '—' }}</span>
        </div>
        <span class="speed__plan-budget">计划日预算 {{ planBudgetText }}</span>
      </div>

      <div class="speed__modes">
        <button
          type="button"
          class="speed__mode"
          :class="{ 'is-active': mode === 'boost', 'is-disabled': boostBlocked }"
          :disabled="boostBlocked"
          @click="mode = 'boost'"
        >
          <span class="speed__mode-title">一键起量</span>
          <span class="speed__mode-sub">短时加预算探索直播间购买</span>
        </button>
        <button
          type="button"
          class="speed__mode"
          :class="{ 'is-active': mode === 'control', 'is-disabled': controlBlocked }"
          :disabled="controlBlocked"
          @click="mode = 'control'"
        >
          <span class="speed__mode-title">一键控量</span>
          <span class="speed__mode-sub">30 分钟内限制主计划最多消耗</span>
        </button>
      </div>

      <el-alert
        v-if="blockReason"
        class="speed__alert"
        :title="blockReason"
        type="warning"
        :closable="false"
        show-icon
      />

      <template v-if="mode === 'boost'">
        <el-form label-width="96px" label-position="left" class="speed__form">
          <el-form-item label="探索目标">
            <el-tag type="success" effect="light">直播间购买</el-tag>
            <span class="speed__hint">{{ EXTERNAL_ACTION }}</span>
          </el-form-item>
          <el-form-item label="起量预算">
            <el-input-number
              v-model="budget"
              class="speed__input"
              :precision="2"
              :step="100"
              :controls="false"
              :min="0"
              placeholder="100 元起，低于日预算"
            />
            <span class="speed__unit">元</span>
          </el-form-item>
          <el-form-item label="起量时长">
            <el-input-number
              v-model="duration"
              class="speed__input"
              :min="0.5"
              :max="24"
              :step="0.5"
              :precision="1"
              controls-position="right"
              placeholder="请输入 0.5~24"
            />
            <span class="speed__unit">小时</span>
            <div class="speed__hint speed__hint--below">平台限制 0.5~24 小时，步进 0.5 小时</div>
          </el-form-item>
        </el-form>
        <p class="speed__note">
          起量预算是独立探索预算，不占主计划日预算；官方建议 100~1000 元起，
          99999 这类虚假预算有爆量风险。起量任务与一键控量互斥。
        </p>
      </template>

      <template v-else>
        <el-form label-width="96px" label-position="left" class="speed__form">
          <el-form-item label="控量预算">
            <el-input-number
              v-model="budget"
              class="speed__input"
              :precision="2"
              :step="100"
              :controls="false"
              :min="0"
              placeholder="控量时间内最多可消耗的预算"
            />
            <span class="speed__unit">元</span>
          </el-form-item>
          <el-form-item label="控量时长">
            <el-input model-value="0.5 小时" disabled class="speed__input" />
          </el-form-item>
        </el-form>
        <div class="speed__hint-block">
          <div class="speed__hint-title">{{ controlBudgetHint }}</div>
          <div class="speed__hint-body">
            控量时长固定 0.5 小时、不可修改；控量生效后全域主计划在控量时间内最多消耗该预算。
          </div>
        </div>
        <div class="speed__manual">
          <el-button link type="primary" :loading="marking" @click="markControl">
            后台已在控量？手动标记
          </el-button>
          <span class="speed__manual-hint">平台无控量查询接口，标记后本地计 0.5 小时</span>
        </div>
        <p class="speed__note">{{ state.note }}</p>
      </template>
    </div>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="submit">
        {{ mode === 'boost' ? '发起一键起量' : '发起一键控量' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { createSmartBoost, createSmartControl, markSmartControl } from '@/api/modules/batch'
import { formatMoneyOrDash } from '@/utils/format'

const EXTERNAL_ACTION = 'AD_CONVERT_TYPE_LIVE_SUCCESSORDER_PAY'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  advertiserId: { type: String, default: '' },
  planId: { type: String, default: '' },
  planName: { type: String, default: '' },
  planBudget: { type: Number, default: null },
  // /batch/live-plan/speed-state 的返回：{ boost, control, note, controlBudgetHint }
  state: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['update:modelValue', 'done'])

const mode = ref('boost')
const budget = ref(null)
const duration = ref(null)
const submitting = ref(false)
const marking = ref(false)

const planBudgetText = computed(() => formatMoneyOrDash(props.planBudget))
const controlBudgetHint = computed(
  () => props.state?.controlBudgetHint || '控量时间内全域主计划最多可消耗的预算',
)
const boostBlocked = computed(() => Boolean(props.state?.control?.running))
const controlBlocked = computed(() => Boolean(props.state?.boost?.running))
const blockReason = computed(() => {
  if (boostBlocked.value) {
    return `一键起量与一键控量互斥：该计划正在一键控量（预算 ${formatMoneyOrDash(
      props.state?.control?.budget,
    )}），请先暂停控量再起量。平台原文：当前存在进行中的一键调速任务，请勿重复添加（code=40000）。`
  }
  if (controlBlocked.value) {
    return `一键控量与一键起量互斥：该计划正在一键起量（任务 ${
      props.state?.boost?.taskId || '—'
    }，平台状态 ${
      props.state?.boost?.status || '—'
    }），请先结束后再控量。平台原文：当前存在进行中的辅项目的一键起量任务（code=40000）。`
  }
  return ''
})

const reset = () => {
  mode.value = boostBlocked.value ? 'control' : 'boost'
  budget.value = null
  // 新建起量任务不预填时长（官方默认空），由校验强制输入 0.5~24
  duration.value = null
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) reset()
  },
)

const parseError = (error) => {
  const detail = error?.response?.data?.detail
  const message = typeof detail === 'string' ? detail : detail?.message
  const platformCode = typeof detail === 'object' ? detail?.platformCode : null
  const platformMessage = typeof detail === 'object' ? detail?.platformMessage : ''
  const suffix = platformCode !== null && platformCode !== undefined
    ? `（平台 code=${platformCode}${platformMessage ? `：${platformMessage}` : ''}）`
    : ''
  return { detail, message, suffix }
}

// 手动标记：处理千川后台已发起、本系统没探测到的控量（平台无查询接口）
const markControl = async () => {
  try {
    await ElMessageBox.confirm(
      '仅在本系统标记为「正在一键控量」并开始 0.5 小时倒计时，不会向平台创建任务。',
      '手动标记正在控量',
      { type: 'warning', confirmButtonText: '确认标记', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  marking.value = true
  try {
    const result = await markSmartControl({
      advertiserId: props.advertiserId,
      planId: props.planId,
    })
    ElMessage.success('已标记为正在一键控量（本地 0.5 小时倒计时）')
    emit('done', { ...result, kind: 'control', durationHours: 0.5 })
    emit('refresh')
    emit('update:modelValue', false)
  } catch (error) {
    const { message, suffix } = parseError(error)
    ElMessage.error(`${message || '标记失败'}${suffix}`)
  } finally {
    marking.value = false
  }
}

const submit = async () => {
  const value = Number(budget.value)
  if (!Number.isFinite(value) || value <= 0) {
    ElMessage.warning('请输入有效的预算金额')
    return
  }
  if (mode.value === 'boost') {
    if (boostBlocked.value) {
      ElMessage.warning(blockReason.value)
      return
    }
    if (value < 100) {
      ElMessage.warning('起量预算不能低于 100 元（平台允许 100 元起）')
      return
    }
    if (props.planBudget > 0 && value >= props.planBudget) {
      ElMessage.warning(`一键起量预算须低于计划日预算 ¥${props.planBudget}`)
      return
    }
    if (
      duration.value === null ||
      duration.value === undefined ||
      !Number.isFinite(Number(duration.value))
    ) {
      ElMessage.warning('请输入起量时长（0.5~24 小时，步进 0.5 小时）')
      return
    }
    if (duration.value < 0.5 || duration.value > 24) {
      ElMessage.warning(`起量时长需在 0.5~24 小时之间（当前 ${duration.value} 小时）`)
      return
    }
    if (Math.abs(duration.value * 2 - Math.round(duration.value * 2)) > 1e-6) {
      ElMessage.warning(`起量时长需为 0.5 小时的整数倍（当前 ${duration.value} 小时）`)
      return
    }
  } else {
    if (controlBlocked.value) {
      ElMessage.warning(blockReason.value)
      return
    }
    if (props.planBudget > 0 && value > props.planBudget) {
      ElMessage.warning(`控量预算不能高于计划日预算 ¥${props.planBudget}`)
      return
    }
  }

  const label = mode.value === 'boost'
    ? `一键起量 ${value} 元 / ${duration.value} 小时`
    : `一键控量 ${value} 元 / 0.5 小时`
  try {
    await ElMessageBox.confirm(
      `将直接在该直播计划创建「${label}」，提交后立即在线上生效。`,
      '二次确认',
      { type: 'warning', confirmButtonText: '确认发起', cancelButtonText: '取消' },
    )
  } catch {
    return
  }

  submitting.value = true
  try {
    const payload = {
      advertiserId: props.advertiserId,
      planId: props.planId,
      budget: value,
      confirmed: true,
    }
    const result = mode.value === 'boost'
      ? await createSmartBoost({ ...payload, duration: duration.value })
      : await createSmartControl(payload)
    ElMessage.success(`${label} 创建成功（平台 code=${result?.platformCode ?? 0}）`)
    emit('done', result)
    emit('update:modelValue', false)
  } catch (error) {
    const { detail, message, suffix } = parseError(error)
    if (detail?.controlMarked) {
      // 平台回「已有进行中的一键调速任务」：后端已本地标记为控量，切换成暂停按钮
      ElMessage.warning(message)
      emit('refresh')
      emit('update:modelValue', false)
      return
    }
    ElMessage.error(`${message || '创建失败，请查看后端日志'}${suffix}`)
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.speed {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.speed__plan {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid var(--qc-line);
  border-radius: 10px;
  background: #f8fafc;
}

.speed__plan-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.speed__plan-name {
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.speed__plan-budget {
  font-size: 12px;
  color: var(--qc-ink-3);
  white-space: nowrap;
}

.speed__modes {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.speed__mode {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px;
  border: 1px solid var(--qc-line);
  border-radius: 10px;
  background: #fff;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.speed__mode.is-active {
  border-color: var(--qc-primary);
  box-shadow: 0 0 0 1px var(--qc-primary) inset;
}

.speed__mode.is-disabled {
  background: #f5f6f8;
  color: var(--qc-ink-3);
  cursor: not-allowed;
}

.speed__mode-title {
  font-size: 14px;
  font-weight: 600;
}

.speed__mode-sub {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  line-height: 1.4;
}

.speed__alert {
  margin: 0;
}

.speed__form {
  margin-top: 2px;
}

.speed__input {
  width: 200px;
}

.speed__unit {
  margin-left: 8px;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.speed__hint {
  margin-left: 8px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

/* 说明文字独占一行，显示在输入框下方 */
.speed__hint--below {
  flex: 0 0 100%;
  margin: 4px 0 0;
}

.speed__hint-block {
  padding: 10px 12px;
  border-left: 3px solid var(--qc-primary);
  border-radius: 6px;
  background: #f3f6ff;
}

.speed__hint-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--qc-primary);
}

.speed__hint-body {
  margin-top: 3px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-2);
}

.speed__manual {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: -4px;
}

.speed__manual-hint {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.speed__note {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}
</style>
