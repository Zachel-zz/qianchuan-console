<template>
  <div class="big-event">
    <el-alert
      class="big-event__hint"
      type="info"
      :closable="false"
      show-icon
      title="命中窗口期内，自动追投只 add、不追投"
      description="窗口按自然日计算（含起止日）：命中当天只为在投计划追加预算/素材，不新建调控任务，也不做放量或控成本追投。"
    />

    <div class="big-event__toolbar">
      <DateRangePicker
        :period="period"
        :model-value="customRange"
        :extra-presets="ALL_PRESET"
        @change="onDateRangeChange"
      />
      <el-button type="primary" size="small" @click="openCreate">新增窗口</el-button>
      <el-button size="small" :loading="loading" @click="load">刷新</el-button>
      <span class="muted big-event__meta">
        共 {{ filteredRows.length }} 个窗口，广告主留空表示全账户生效
      </span>
    </div>

    <el-table v-loading="loading" :data="pageRows" size="small" empty-text="暂无大场活动窗口">
      <el-table-column label="生效范围" min-width="200">
        <template #default="{ row }">
          <el-tag v-if="!row.advertiserId" size="small" type="warning" effect="plain">全账户生效</el-tag>
          <span v-else>{{ accountName(row.advertiserId) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="起止日期" width="230">
        <template #default="{ row }">
          <span class="mono">{{ row.startDate }}</span>
          <span class="muted"> 至 </span>
          <span class="mono">{{ row.endDate }}</span>
        </template>
      </el-table-column>
      <el-table-column label="备注" min-width="200">
        <template #default="{ row }">{{ row.remark || '—' }}</template>
      </el-table-column>
      <el-table-column label="是否启用" width="110">
        <template #default="{ row }">
          <el-switch
            :model-value="row.enabled"
            :loading="row.__saving"
            @update:model-value="(value) => toggleEnabled(row, value)"
          />
        </template>
      </el-table-column>
      <el-table-column label="操作" width="130">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
          <el-button link type="danger" @click="handleDelete(row)">删除</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="big-event__pager">
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        :page-sizes="[10, 20, 50, 100, 200]"
        :total="filteredRows.length"
        size="small"
        background
        layout="total, sizes, prev, pager, next"
      />
    </div>

    <el-dialog v-model="dialogVisible" :title="editingId ? '编辑大场活动窗口' : '新增大场活动窗口'" width="520px">
      <el-form label-position="top">
        <el-form-item label="广告主">
          <el-select v-model="form.advertiserId" clearable placeholder="留空 = 全账户生效" style="width: 100%">
            <el-option
              v-for="item in advertiserOptions"
              :key="item.advertiserId"
              :label="item.name"
              :value="item.advertiserId"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="起止日期">
          <el-date-picker
            v-model="form.range"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.remark" maxlength="60" placeholder="如：双12大场" />
        </el-form-item>
        <el-form-item label="是否启用">
          <el-switch v-model="form.enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import {
  createBigEventWindow,
  deleteBigEventWindow,
  fetchBigEventWindows,
  updateBigEventWindow,
} from '@/api/modules/batch'
import DateRangePicker from '@/components/common/DateRangePicker.vue'
import { useAccountStore } from '@/stores/account'
import { resolvePresetRange } from '@/utils/dateRange'

const accountStore = useAccountStore()

// 窗口列表是「生效区间」，默认看全部；选了时间范围就按与区间有交集筛选
const ALL_PRESET = [{ value: 'all', label: '全部', displayText: '全部时间' }]
const period = ref('all')
const customRange = ref([])
const page = ref(1)
const pageSize = ref(10)

const rows = ref([])
const loading = ref(false)
const dialogVisible = ref(false)
const submitting = ref(false)
const editingId = ref(null)

const form = reactive({
  advertiserId: '',
  range: [],
  remark: '',
  enabled: true,
})

const advertiserOptions = computed(() =>
  (accountStore.authorizedAccounts || []).map((item) => ({
    advertiserId: item.advertiserId,
    name: item.name || item.advertiserId,
  })),
)

const accountName = (advertiserId) =>
  advertiserOptions.value.find((item) => item.advertiserId === advertiserId)?.name || advertiserId

const range = computed(() => {
  if (period.value === 'custom') return customRange.value || []
  return resolvePresetRange(period.value) || []
})

// 生效区间与所选时间范围有交集即保留；选的日期落在窗口内也算
const filteredRows = computed(() => {
  const [start, end] = range.value
  if (!start || !end) return rows.value
  return rows.value.filter((row) => {
    const rowStart = row.startDate || ''
    const rowEnd = row.endDate || rowStart
    return rowStart <= end && rowEnd >= start
  })
})

const pageRows = computed(() => {
  const begin = (page.value - 1) * pageSize.value
  return filteredRows.value.slice(begin, begin + pageSize.value)
})

const onDateRangeChange = ({ period: nextPeriod, startDate, endDate }) => {
  if (nextPeriod === 'custom') customRange.value = [startDate, endDate]
  period.value = nextPeriod
  page.value = 1
}

// 筛选或数据变化后页码越界时回退到最后一页，避免出现空白页
watch([filteredRows, pageSize], () => {
  const maxPage = Math.max(1, Math.ceil(filteredRows.value.length / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
})

const load = async () => {
  loading.value = true
  try {
    const data = await fetchBigEventWindows()
    rows.value = (data.items || []).map((item) => ({ ...item, __saving: false }))
  } finally {
    loading.value = false
  }
}

const resetForm = () => {
  form.advertiserId = ''
  form.range = []
  form.remark = ''
  form.enabled = true
}

const openCreate = () => {
  editingId.value = null
  resetForm()
  dialogVisible.value = true
}

const openEdit = (row) => {
  editingId.value = row.id
  form.advertiserId = row.advertiserId || ''
  form.range = [row.startDate, row.endDate]
  form.remark = row.remark || ''
  form.enabled = Boolean(row.enabled)
  dialogVisible.value = true
}

const payloadOf = () => ({
  advertiserId: form.advertiserId || '',
  startDate: form.range?.[0] || '',
  endDate: form.range?.[1] || '',
  remark: form.remark || '',
  enabled: form.enabled,
})

const handleSubmit = async () => {
  if (!form.range || form.range.length !== 2) {
    ElMessage.warning('请选择起止日期')
    return
  }
  submitting.value = true
  try {
    if (editingId.value) {
      await updateBigEventWindow(editingId.value, payloadOf())
      ElMessage.success('窗口已更新')
    } else {
      await createBigEventWindow(payloadOf())
      ElMessage.success('窗口已新增')
    }
    dialogVisible.value = false
    await load()
  } finally {
    submitting.value = false
  }
}

const toggleEnabled = async (row, value) => {
  row.__saving = true
  try {
    await updateBigEventWindow(row.id, {
      advertiserId: row.advertiserId || '',
      startDate: row.startDate,
      endDate: row.endDate,
      remark: row.remark || '',
      enabled: value,
    })
    row.enabled = value
    ElMessage.success(value ? '已启用' : '已停用')
  } finally {
    row.__saving = false
  }
}

const handleDelete = async (row) => {
  try {
    await ElMessageBox.confirm(
      `删除 ${row.startDate} 至 ${row.endDate} 的窗口？删除后当天不再按大场只 add 处理。`,
      '删除大场窗口',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  const data = await deleteBigEventWindow(row.id)
  if (data?.ok) ElMessage.success('已删除')
  await load()
}

onMounted(load)
</script>

<style scoped>
.big-event__hint {
  margin-bottom: 12px;
}

.big-event__toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.big-event__meta {
  font-size: 12px;
}

.big-event__pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}
</style>
