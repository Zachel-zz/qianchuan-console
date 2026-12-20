<template>
  <el-dialog
    :model-value="modelValue"
    title="绑定抖音号"
    width="780px"
    @update:model-value="emit('update:modelValue', $event)"
    @open="onOpen"
  >
    <el-alert
      v-if="dialogError"
      class="dialog-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="dialogError"
    />

    <el-alert
      v-if="syncError"
      class="dialog-alert"
      type="error"
      :closable="false"
      show-icon
      title="抖音号同步失败"
    >
      <template #default>
        <span>{{ syncError }}</span>
        <el-button link type="primary" @click="runSync">重试同步</el-button>
      </template>
    </el-alert>

    <div v-if="syncNotice || syncing" class="sync-note">
      <el-icon v-if="syncing" class="is-loading"><Loading /></el-icon>
      {{ syncing ? '正在从千川账户识别抖音号…' : syncNotice }}
    </div>

    <div v-if="syncFailures.length" class="sync-failures">
      <p class="sync-failures__title">同步失败明细（{{ syncFailures.length }} 个账户）</p>
      <el-table :data="syncFailures" size="small" max-height="180">
        <el-table-column prop="advertiserId" label="千川账户" min-width="150">
          <template #default="{ row }">
            <span class="mono">{{ row.advertiserId || '未返回' }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="code" label="code" width="110">
          <template #default="{ row }">
            <span class="mono">{{ row.code || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="message" label="message" min-width="220" show-overflow-tooltip>
          <template #default="{ row }">{{ row.message || '—' }}</template>
        </el-table-column>
        <el-table-column prop="requestId" label="request_id" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="mono">{{ row.requestId || '—' }}</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div class="aweme-picker">
      <el-input
        v-model="keyword"
        size="small"
        clearable
        placeholder="搜索昵称 / aweme_id / 千川账户"
        class="aweme-picker__search"
      />
      <el-button size="small" :disabled="loading || syncing" @click="loadOptions">刷新候选</el-button>
      <el-button size="small" :loading="syncing" :disabled="loading" @click="runSync">
        同步抖音号
      </el-button>
    </div>

    <el-table
      ref="tableRef"
      v-loading="loading || syncing"
      :data="filteredAwemes"
      size="small"
      max-height="360"
      row-key="awemeId"
      :row-class-name="rowClassName"
      @selection-change="onSelectionChange"
    >
      <el-table-column type="selection" width="44" :selectable="isSelectable" />
      <el-table-column label="抖音号" min-width="210">
        <template #default="{ row }">
          <div class="aweme-cell">
            <img v-if="row.avatarUrl" :src="row.avatarUrl" class="aweme-cell__avatar" alt="" />
            <span v-else class="aweme-cell__avatar aweme-cell__avatar--text">
              {{ initialOf(row.nickname) }}
            </span>
            <div class="aweme-cell__text">
              <span class="aweme-cell__name">{{ row.nickname || '未命名抖音号' }}</span>
              <span class="mono muted">{{ row.awemeId || '— 不可用' }}</span>
            </div>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="关联千川账户（只读）" min-width="250">
        <template #default="{ row }">
          <div v-if="qianchuansOf(row).length" class="aweme-qc">
            <span v-for="account in qianchuansOf(row)" :key="qcId(account)" class="aweme-qc__item">
              {{ qcName(account) || '— 不可用' }}
              <span class="mono muted">{{ qcId(account) }}</span>
            </span>
          </div>
          <span v-else class="muted">未关联</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="150">
        <template #default="{ row }">
          <el-tag v-if="row.boundBrandId" type="info" effect="plain" round size="small">
            {{ boundText(row) }}
          </el-tag>
          <span v-else class="text-success">可绑定</span>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty :description="emptyDescription" :image-size="64">
          <p class="empty-hint">
            {{ emptyHint }}
          </p>
          <el-button
            v-if="!syncing && !loading"
            size="small"
            type="primary"
            @click="runSync"
          >
            同步抖音号
          </el-button>
        </el-empty>
      </template>
    </el-table>

    <div v-if="bindFailures.length" class="bind-failures">
      <p class="bind-failures__title">以下抖音号绑定失败：</p>
      <ul>
        <li v-for="item in bindFailures" :key="item.awemeId">
          {{ item.name }}（{{ item.awemeId }}）：{{ item.message }}
        </li>
      </ul>
    </div>

    <p class="dialog-note">
      只展示已存在的抖音号，不手工输入 aweme_id；千川账户按 aweme_id 自动关联，本页只读。
      已归属其他品牌的抖音号会置灰提示，不会隐藏。
    </p>

    <template #footer>
      <span class="dialog-selected">已选 {{ selected.length }} 个</span>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button
        type="primary"
        :loading="submitting"
        :disabled="!selected.length || syncing"
        @click="submit"
      >
        绑定{{ selected.length ? `（${selected.length}）` : '' }}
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
  syncBrandAwemes,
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
const selected = ref([])
const tableRef = ref(null)
const loading = ref(false)
const syncing = ref(false)
const submitting = ref(false)
const dialogError = ref('')
const loadState = ref('')
const syncError = ref('')
const syncNotice = ref('')
const syncFailures = ref([])
const bindFailures = ref([])

const initialOf = (text) => (text ? String(text).trim().slice(0, 1).toUpperCase() : '抖')

// 后端新字段优先 advertisers[]，兼容旧的 qianchuanAccounts[]
const qianchuansOf = (row) => row.advertisers || row.qianchuanAccounts || []
const qcId = (account) => account.advertiserId ?? account.advertiser_id ?? account.id ?? ''
const qcName = (account) =>
  account.advertiserName ?? account.advertiser_name ?? account.name ?? ''

const isBound = (row) => Boolean(row.boundBrandId)
const isSelectable = (row) => !isBound(row)
const boundText = (row) =>
  String(row.boundBrandId) === String(props.brandId)
    ? '已绑定本品牌'
    : `已属：${row.boundBrandName || `品牌 ${row.boundBrandId}`}`

const filteredAwemes = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return awemes.value
  return awemes.value.filter((row) => {
    const haystack = [
      row.nickname,
      row.awemeId,
      ...qianchuansOf(row).flatMap((account) => [qcId(account), qcName(account)]),
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    return haystack.includes(text)
  })
})

const rowClassName = ({ row }) => (isBound(row) ? 'aweme-row--disabled' : '')

const emptyDescription = computed(() => {
  if (loading.value || syncing.value) return '正在读取抖音号…'
  if (loadState.value === 'notReady') return '抖音号候选接口未就绪（HTTP 404）'
  if (syncError.value) return '同步失败，暂未获取到抖音号'
  return '暂无可绑定的抖音号'
})

const emptyHint = computed(() => {
  if (loadState.value === 'notReady') {
    return '后端 aweme-options 接口未就绪；可点「同步抖音号」重试，或检查千川账户是否已关联 aweme_id。'
  }
  if (syncError.value) return '同步失败原因见上方提示；修复后可重新同步，不会静默显示为空。'
  return '已自动尝试同步一次；若仍为空，说明千川账户侧尚未识别到抖音号。'
})

const onSelectionChange = (rows) => {
  selected.value = rows
}

const normalizeFailures = (result) => {
  const list =
    result?.results ||
    result?.items ||
    result?.accounts ||
    result?.failures ||
    result?.failedAccounts ||
    result?.failed_accounts ||
    result?.errors ||
    []
  if (!Array.isArray(list)) return []
  const successCodes = new Set(['0', '200', 'OK', 'SUCCESS'])
  return list
    .map((item) => ({
      advertiserId:
        item.advertiserId ?? item.advertiser_id ?? item.accountId ?? item.account_id ?? '',
      code: item.code ?? item.errorCode ?? item.error_code ?? '',
      message: item.message ?? item.msg ?? item.detail ?? item.error ?? '',
      requestId: item.requestId ?? item.request_id ?? '',
      ok: item.success ?? item.ok,
    }))
    .filter((item) => {
      if (item.ok === false) return true
      if (item.ok === true) return false
      return Boolean(item.code) && !successCodes.has(String(item.code).toUpperCase())
    })
}

const loadOptions = async () => {
  dialogError.value = ''
  loadState.value = ''
  selected.value = []
  tableRef.value?.clearSelection()
  loading.value = true
  try {
    if (props.demo) {
      awemes.value = mockAwemeOptions().awemes
      syncNotice.value = '示例数据：不调用真实同步接口'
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

const runSync = async () => {
  if (props.demo) {
    ElMessage.info('示例模式不调用真实同步接口')
    return
  }
  syncError.value = ''
  syncFailures.value = []
  syncNotice.value = ''
  bindFailures.value = []
  syncing.value = true
  try {
    const result = await syncBrandAwemes({ brandId: props.brandId })
    syncFailures.value = normalizeFailures(result)
    const failedCount =
      Number(result?.failed ?? result?.failedCount ?? result?.failed_count ?? 0) ||
      syncFailures.value.length
    if (result?.message) {
      syncNotice.value = result.message
    } else {
      syncNotice.value = `同步完成：新增 ${result?.created ?? 0} 个，更新 ${result?.updated ?? 0} 个，失败 ${failedCount} 个`
    }
    if (failedCount > 0 && !syncFailures.value.length) {
      syncNotice.value += '；后端未返回逐账户明细'
    }
    // 同步完成后重新拉候选，不把同步结果当成绑定结果
    await loadOptions()
  } catch (error) {
    syncError.value = brandErrorText(error)
  } finally {
    syncing.value = false
  }
}

const onOpen = async () => {
  dialogError.value = ''
  syncError.value = ''
  syncFailures.value = []
  syncNotice.value = ''
  bindFailures.value = []
  keyword.value = ''
  await loadOptions()
  // 池子为空时先自动识别/同步一次，再重新拉候选
  if (!props.demo && !awemes.value.length && !loadState.value) {
    await runSync()
  }
}

const submit = async () => {
  if (!selected.value.length) {
    ElMessage.warning('请选择要绑定的抖音号')
    return
  }
  if (props.demo) {
    ElMessage.warning('示例模式只读：请去掉 ?mock=1 后调用真实接口')
    return
  }
  dialogError.value = ''
  bindFailures.value = []
  submitting.value = true
  try {
    let success = 0
    const failures = []
    // 逐条绑定：后端单条契约为 { awemeId }，多选时逐条调用并逐条反馈
    for (const row of selected.value) {
      try {
        await bindBrandAweme(props.brandId, { awemeId: row.awemeId })
        success += 1
      } catch (error) {
        failures.push({
          awemeId: row.awemeId,
          name: row.nickname || row.awemeId,
          message: brandErrorText(error),
        })
      }
    }
    bindFailures.value = failures
    if (failures.length) {
      dialogError.value = `${success} 个绑定成功，${failures.length} 个失败；失败原因见下方明细`
      emit('saved')
      await loadOptions()
      return
    }
    ElMessage.success(`已绑定 ${success} 个抖音号`)
    emit('update:modelValue', false)
    emit('saved')
  } catch (error) {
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

.sync-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 10px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.sync-failures {
  margin-bottom: 12px;
  padding: 8px 10px;
  border: 1px solid rgba(179, 38, 30, 0.28);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-danger-soft);
}

.sync-failures__title {
  margin: 0 0 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--qc-danger);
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

.aweme-qc__item {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.dialog-note {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--qc-ink-3);
}

.empty-hint {
  margin: 6px 0 10px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.bind-failures {
  margin-top: 10px;
  padding: 8px 10px;
  border: 1px solid rgba(179, 38, 30, 0.28);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-danger-soft);
  font-size: 11.5px;
  color: var(--qc-ink-2);
}

.bind-failures__title {
  margin: 0 0 4px;
  font-weight: 600;
  color: var(--qc-danger);
}

.bind-failures ul {
  margin: 0;
  padding-left: 16px;
}

.dialog-selected {
  float: left;
  font-size: 11.5px;
  color: var(--qc-ink-3);
  line-height: 24px;
}

/* 已归属品牌的候选不可选，视觉降级但保留展示 */
:deep(.aweme-row--disabled) {
  color: var(--qc-ink-3);
}
</style>
