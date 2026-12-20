<template>
  <el-dialog
    :model-value="modelValue"
    title="绑定抖音号"
    width="720px"
    @update:model-value="emit('update:modelValue', $event)"
    @open="loadOptions"
  >
    <el-alert
      v-if="dialogError"
      class="dialog-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="dialogError"
    />

    <div class="aweme-picker">
      <el-input
        v-model="keyword"
        size="small"
        clearable
        placeholder="搜索昵称 / aweme_id / 千川账户"
        class="aweme-picker__search"
      />
      <el-button size="small" @click="loadOptions">刷新候选</el-button>
    </div>

    <el-table
      v-loading="loading"
      :data="filteredAwemes"
      size="small"
      max-height="360"
      highlight-current-row
      :row-class-name="rowClassName"
      @row-click="onRowClick"
    >
      <el-table-column label="抖音号" min-width="210">
        <template #default="{ row }">
          <div class="aweme-cell">
            <img v-if="row.avatarUrl" :src="row.avatarUrl" class="aweme-cell__avatar" alt="" />
            <span v-else class="aweme-cell__avatar aweme-cell__avatar--text">
              {{ initialOf(row.nickname) }}
            </span>
            <div class="aweme-cell__text">
              <span class="aweme-cell__name">{{ row.nickname || '未命名抖音号' }}</span>
              <span class="mono muted">{{ row.awemeId }}</span>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="关联千川账户（只读）" min-width="240">
        <template #default="{ row }">
          <div v-if="(row.qianchuanAccounts || []).length" class="aweme-qc">
            <span v-for="account in row.qianchuanAccounts" :key="account.advertiserId">
              {{ account.name || '— 不可用' }}
              <span class="mono muted">{{ account.advertiserId }}</span>
            </span>
          </div>
          <span v-else class="muted">未关联</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="140">
        <template #default="{ row }">
          <el-tag v-if="isBound(row)" type="info" effect="plain" round size="small">
            已属：{{ row.boundBrandName || `品牌 ${row.boundBrandId}` }}
          </el-tag>
          <span v-else class="text-success">可绑定</span>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty
          :description="loadState === 'notReady' ? '抖音号候选接口未就绪（HTTP 404）' : '暂无可绑定的抖音号'"
          :image-size="64"
        >
          <p class="empty-hint">
            可先点「同步抖音号」从千川账户识别；若仍为空，说明账户尚未关联 aweme_id。
          </p>
        </el-empty>
      </template>
    </el-table>

    <p class="dialog-note">
      只展示已存在的抖音号，不手工输入 aweme_id；千川账户按 aweme_id 自动关联，本页只读。
    </p>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" :disabled="!selected" @click="submit">
        绑定
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'

import {
  bindBrandAweme,
  brandErrorText,
  brandRequestState,
  fetchAwemeOptions,
} from '@/api/modules/brand'
import { mockAwemeOptions } from '@/api/modules/brandMock'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  brandId: { type: [Number, String], required: true },
  demo: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'saved'])

const keyword = ref('')
const awemes = ref([])
const selected = ref(null)
const loading = ref(false)
const submitting = ref(false)
const dialogError = ref('')
const loadState = ref('')

const initialOf = (text) => (text ? String(text).trim().slice(0, 1).toUpperCase() : '抖')

const isBound = (row) =>
  Boolean(row.boundBrandId) && String(row.boundBrandId) !== String(props.brandId)

const filteredAwemes = computed(() => {
  // 已属于本品牌的抖音号不再出现在候选里，避免重复绑定
  const pool = awemes.value.filter(
    (row) => !(row.boundBrandId && String(row.boundBrandId) === String(props.brandId)),
  )
  const text = keyword.value.trim().toLowerCase()
  if (!text) return pool
  return pool.filter((row) => {
    const haystack = [
      row.nickname,
      row.awemeId,
      ...(row.qianchuanAccounts || []).flatMap((account) => [account.advertiserId, account.name]),
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    return haystack.includes(text)
  })
})

const rowClassName = ({ row }) =>
  [isBound(row) ? 'aweme-row--disabled' : '', selected.value?.awemeId === row.awemeId ? 'aweme-row--selected' : '']
    .filter(Boolean)
    .join(' ')

const onRowClick = (row) => {
  if (isBound(row)) {
    ElMessage.warning(`该抖音号已归属：${row.boundBrandName || `品牌 ${row.boundBrandId}`}`)
    return
  }
  selected.value = row
}

const loadOptions = async () => {
  dialogError.value = ''
  loadState.value = ''
  selected.value = null
  keyword.value = ''
  loading.value = true
  try {
    if (props.demo) {
      awemes.value = mockAwemeOptions().awemes
      return
    }
    const data = await fetchAwemeOptions()
    awemes.value = data?.awemes || data?.items || []
  } catch (error) {
    const state = brandRequestState(error)
    loadState.value = state.kind
    dialogError.value = state.text
    awemes.value = []
  } finally {
    loading.value = false
  }
}

const submit = async () => {
  if (!selected.value) {
    ElMessage.warning('请选择要绑定的抖音号')
    return
  }
  if (isBound(selected.value)) {
    ElMessage.warning('该抖音号已归属其他品牌，不能重复绑定')
    return
  }
  dialogError.value = ''
  submitting.value = true
  try {
    await bindBrandAweme(props.brandId, { awemeId: selected.value.awemeId })
    ElMessage.success('抖音号已绑定')
    emit('update:modelValue', false)
    emit('saved')
  } catch (error) {
    // 409 已属其他品牌 / 重复绑定：直接显示后端原因
    dialogError.value = brandErrorText(error)
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.dialog-alert {
  margin-bottom: 12px;
}

.aweme-picker {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
}

.aweme-picker__search {
  width: 320px;
}

.aweme-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.aweme-cell__avatar {
  width: 26px;
  height: 26px;
  border: 1px solid var(--qc-line-strong);
  border-radius: 50%;
  object-fit: cover;
  flex: none;
}

.aweme-cell__avatar--text {
  display: grid;
  place-items: center;
  background: var(--qc-inset);
  color: var(--qc-ink-2);
  font-size: 11px;
  font-weight: 700;
}

.aweme-cell__text {
  display: flex;
  flex-direction: column;
  line-height: 1.35;
}

.aweme-cell__name {
  font-size: 12.5px;
  color: var(--qc-ink);
}

.aweme-qc {
  display: flex;
  flex-direction: column;
  line-height: 1.45;
  font-size: 12px;
}

.dialog-note {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--qc-ink-3);
}

.empty-hint {
  margin: 6px 0 0;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

/* 已归属其他品牌的候选不可选，视觉上降级并保留原因 */
:deep(.aweme-row--disabled) {
  color: var(--qc-ink-3);
  cursor: not-allowed;
}

:deep(.aweme-row--selected) {
  background: var(--qc-primary-soft);
}
</style>
