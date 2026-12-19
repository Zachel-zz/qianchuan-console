<template>
  <section class="la" data-testid="live-analysis-panel">
    <!-- 口径提示必须常驻可见，不能折叠成小字或 tooltip -->
    <div class="la__caliber" data-testid="live-analysis-caliber">
      <el-icon class="la__caliber-icon"><WarningFilled /></el-icon>
      <div>
        <p class="la__caliber-title">
          素材消耗为估算，场次指标为平台口径；真实 token 校准前场次指标待校准
        </p>
        <p class="la__caliber-desc">
          素材层最小颗粒是小时桶（平台素材报表无 5 分钟维度），归因为整小时桶估算；
          AIGC / AI成片当前无接口，合并展示；有接口后拆分。
          素材合计与场次总消耗的差额见 overflowCost。
          表中「-」表示本场指标未就绪或字段未返回，不代表 0。
        </p>
      </div>
    </div>

    <div class="la__filters">
      <div class="la__filter">
        <span class="la__label">账户</span>
        <el-select
          v-model="advertiserId"
          class="la__account"
          size="small"
          filterable
          placeholder="全部有权限账户"
          @change="handleAccountChange"
        >
          <el-option label="全部有权限账户" value="" />
          <el-option
            v-for="item in accountStore.accounts"
            :key="item.advertiserId"
            :label="item.name || item.advertiserId"
            :value="item.advertiserId"
            :disabled="item.authStatus === 'pending'"
          >
            <span>{{ item.name || item.advertiserId }}</span>
            <span v-if="item.authStatus === 'pending'" class="la__option-hint">无权限</span>
          </el-option>
        </el-select>
      </div>
      <div class="la__filter">
        <span class="la__label">开播日期</span>
        <DateRangePicker
          :period="period"
          :model-value="customRange"
          :presets="datePresets"
          @change="handleDateChange"
        />
        <span
          v-if="dateClamped"
          class="la__scope-hint"
          data-testid="live-analysis-date-hint"
        >
          <el-icon><WarningFilled /></el-icon>
          直播分析只含昨日及之前
        </span>
      </div>
      <span class="la__hint">按北京日切 · 默认按开播时间倒序 · 默认每页 10 条</span>
      <el-button class="la__refresh" size="small" :loading="loading" @click="reload">
        刷新
      </el-button>
    </div>

    <!-- 今日场次：由 today_live/room/get 落库，只补展示，不改历史日期上限与小时桶归因 -->
    <section class="panel la__today" data-testid="live-analysis-today">
      <div class="panel__head">
        <h2 class="panel__title">
          今日在播 / 今日场次
          <span class="tag-soft">today_live</span>
        </h2>
        <div class="la__today-meta">
          <span v-if="todayLiveCount" class="la__live-tag">
            <i class="led" />
            在播 {{ todayLiveCount }}
          </span>
          <span class="la__hint">{{ todayTotal }} 场</span>
          <el-button size="small" :loading="todayLoading" @click="loadToday">刷新今日</el-button>
        </div>
      </div>

      <p class="la__today-hint">
        今日场次由 today_live/room/get 写入，实际开播时间取场次详情；
        今日平台接口未给可用消耗 / GMV / ROI，本区不做金额展示，避免用 0 冒充。
      </p>

      <el-alert
        v-if="todayError"
        class="la__alert"
        type="error"
        :closable="false"
        show-icon
        title="今日场次加载失败"
        data-testid="live-analysis-today-error"
      >
        <div class="la__alert-body">
          <span class="la__alert-text">{{ todayError }}</span>
          <el-button size="small" type="primary" plain @click="loadToday">重试</el-button>
        </div>
      </el-alert>

      <el-alert
        v-else-if="todayNotice"
        class="la__alert"
        :type="todayNotice.type"
        :closable="false"
        show-icon
        :title="todayNotice.title"
        data-testid="live-analysis-today-notice"
      >
        <div class="la__alert-body">
          <span class="la__alert-text">{{ todayNotice.desc }}</span>
          <el-button v-if="todayNotice.retry" size="small" type="primary" plain @click="loadToday">
            重试
          </el-button>
        </div>
      </el-alert>

      <el-table
        v-loading="todayLoading"
        :data="todayRows"
        class="la__table"
        data-testid="live-analysis-today-table"
        size="small"
        row-key="rowKey"
        @row-click="openDetail"
      >
        <el-table-column label="账户" min-width="118">
          <template #default="{ row }">
            <div class="la__account-cell">
              <span class="la__account-name">{{ row.advertiserName || row.advertiserId }}</span>
              <span class="la__sub mono">{{ row.advertiserId }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="room_id" min-width="200">
          <template #default="{ row }">
            <div class="la__room-text">
              <span class="la__room-title" :title="row.roomTitle || row.roomId">
                {{ row.roomTitle || '未命名直播间' }}
              </span>
              <span class="la__sub mono">roomId {{ row.roomId }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="实际开播时间（北京）" min-width="158">
          <template #default="{ row }">
            <div class="la__time">
              <span class="num">{{ fullDateTime(row.startAt) }}</span>
              <span class="la__sub">取场次详情实际开播</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="状态" min-width="96">
          <template #default="{ row }">
            <span class="la__status">
              <i class="led" :class="statusDotClass(row.status)" />
              {{ row.statusLabel || row.status || '未知' }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="账户在投计划数" min-width="132" align="right">
          <template #header>
            <el-tooltip
              content="账户维度在投计划数（与账户汇总同源 activePlanCount），不是单场次计划数；今日场次接口暂未返回 room_delivery 场次级字段"
              placement="top"
              :show-after="120"
            >
              <span class="la__th-help">账户在投计划数</span>
            </el-tooltip>
          </template>
          <template #default="{ row }">
            <QcUnavailable
              :value="planCountOf(row)"
              :reason="planCountReason"
              kind="pending"
              format="number"
            />
          </template>
        </el-table-column>

        <template #empty>
          <el-empty
            class="la__empty"
            :description="todayLoading ? '正在读取今日场次…' : '今日暂无 today_live 场次'"
            :image-size="64"
          >
            <p v-if="!todayLoading" class="la__empty-hint">{{ todayEmptyHint }}</p>
            <el-button v-if="!todayLoading" size="small" @click="loadToday">重新加载</el-button>
          </el-empty>
        </template>
      </el-table>

      <p v-if="todayTotal > todayRows.length" class="la__today-more">
        共 {{ todayTotal }} 场，本区展示最近 {{ todayRows.length }} 场
      </p>
    </section>

    <!-- 历史场次：昨日及之前 -->
    <el-alert
      v-if="error"
      class="la__alert"
      type="error"
      :closable="false"
      show-icon
      title="场次加载失败"
      data-testid="live-analysis-error"
    >
      <div class="la__alert-body">
        <span class="la__alert-text">{{ error }}</span>
        <el-button size="small" type="primary" plain @click="reload">重试</el-button>
      </div>
    </el-alert>

    <el-alert
      v-else-if="historyAlert"
      class="la__alert"
      :type="historyAlert.type"
      :closable="false"
      show-icon
      :title="historyAlert.title"
      data-testid="live-analysis-status-alert"
    >
      <div class="la__alert-body">
        <span class="la__alert-text">{{ historyAlert.desc }}</span>
        <el-button size="small" type="primary" plain @click="reload">重试</el-button>
      </div>
    </el-alert>

    <el-alert
      v-else-if="note && historyEmptyState === 'none'"
      class="la__alert"
      type="info"
      :closable="false"
      show-icon
      :title="note"
    />

    <section class="panel la__panel">
      <div class="panel__head">
        <h2 class="panel__title">直播场次</h2>
        <span class="tag-soft">{{ total }} 场</span>
      </div>

      <!-- v3 已停用：历史只剩本地观测，不是权限错误，也不能用空表暗示没有场次 -->
      <div
        v-if="historyEmptyState === 'local_only'"
        class="la__denied la__denied--local"
        data-testid="live-analysis-local-only-empty"
      >
        <el-icon class="la__denied-icon"><InfoFilled /></el-icon>
        <h3 class="la__denied-title">历史场次仅本地观测，无法回补</h3>
        <p class="la__denied-desc">
          场次发现已切换 today_live/room/get。当前应用为千川应用，
          v3 report/live_room/analysis/get 属巨量引擎接口，千川权限点表中无此项，已停用。
          昨日及之前的历史场次只保留本地已观测记录，无法回补；这不代表没有场次，也不代表消耗为 0。
          今日场次可在上方「今日在播 / 今日场次」查看。
        </p>
        <dl class="la__denied-meta">
          <div>
            <dt>场次发现</dt>
            <dd>{{ discoveryText }}</dd>
          </div>
          <div>
            <dt>切换说明</dt>
            <dd>{{ statusHintText }}</dd>
          </div>
        </dl>
        <ul v-if="localOnlyAccounts.length" class="la__denied-list">
          <li v-for="item in localOnlyAccounts" :key="item.advertiserId">
            <span class="mono">{{ accountLabel(item.advertiserId) }}</span>
            <span>{{ item.message || '仅本地观测，无法回补' }}</span>
          </li>
        </ul>
        <el-button type="primary" plain @click="reload">重试</el-button>
      </div>

      <!-- 真实 40002（其他接口/历史记录）仍按权限问题展示 -->
      <div
        v-else-if="historyEmptyState === 'permission'"
        class="la__denied"
        data-testid="live-analysis-permission-empty"
      >
        <el-icon class="la__denied-icon"><Lock /></el-icon>
        <h3 class="la__denied-title">缺少直播场次报表权限</h3>
        <p class="la__denied-desc">
          接口对所选账户返回 40002 无权限，昨日及之前的场次暂时取不到。
          这不代表没有场次，也不代表消耗为 0；今日场次可在上方「今日在播 / 今日场次」查看。
        </p>
        <dl class="la__denied-meta">
          <div>
            <dt>平台返回</dt>
            <dd class="mono">{{ platformCodeText }}</dd>
          </div>
          <div>
            <dt>平台原文</dt>
            <dd class="mono la__denied-message">{{ statusMessageText }}</dd>
          </div>
          <div>
            <dt>处理建议</dt>
            <dd>{{ statusHintText }}</dd>
          </div>
        </dl>
        <ul v-if="deniedAccounts.length > 1" class="la__denied-list">
          <li v-for="item in deniedAccounts" :key="item.advertiserId">
            <span class="mono">{{ accountLabel(item.advertiserId) }}</span>
            <span>{{ item.message || '平台未返回错误原文' }}</span>
          </li>
        </ul>
        <el-button type="primary" plain @click="reload">重试</el-button>
      </div>

      <div
        v-else-if="historyEmptyState === 'partial'"
        class="la__denied la__denied--partial"
        data-testid="live-analysis-partial-empty"
      >
        <el-icon class="la__denied-icon"><WarningFilled /></el-icon>
        <h3 class="la__denied-title">{{ partialTitle }}</h3>
        <p class="la__denied-desc">
          <template v-if="partialHasDenied">
            {{ deniedAccounts.length }} / {{ historyAccountCount }} 个账户返回 40002，
            其余账户在所选范围内也没有已同步场次，因此列表为空；不代表消耗为 0。
          </template>
          <template v-else>
            {{ localOnlyAccounts.length }} / {{ historyAccountCount }} 个账户历史场次仅本地观测，
            其余账户在所选范围内也没有已同步场次，因此列表为空；不代表消耗为 0。
          </template>
        </p>
        <dl class="la__denied-meta">
          <div>
            <dt>场次发现</dt>
            <dd>{{ discoveryText }}</dd>
          </div>
          <div>
            <dt>说明</dt>
            <dd>{{ partialHasDenied ? statusMessageText : statusHintText }}</dd>
          </div>
        </dl>
        <el-button type="primary" plain @click="reload">重试</el-button>
      </div>

      <el-table
        v-else
        v-loading="loading"
        :data="rows"
        class="la__table"
        data-testid="live-analysis-table"
        size="small"
        row-key="rowKey"
        @row-click="openDetail"
      >
        <el-table-column label="账户" min-width="118">
          <template #default="{ row }">
            <div class="la__account-cell">
              <span class="la__account-name">{{ row.advertiserName || row.advertiserId }}</span>
              <span class="la__sub mono">{{ row.advertiserId }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="直播间" min-width="230">
          <template #default="{ row }">
            <div class="la__room">
              <RoomAvatar
                size="md"
                :src="row.roomCover"
                :name="row.roomTitle || row.anchorNick || row.roomId"
              />
              <div class="la__room-text">
                <span class="la__room-title" :title="row.roomTitle || row.roomId">
                  {{ row.roomTitle || '未命名直播间' }}
                </span>
                <span class="la__sub mono">
                  roomId {{ row.roomId }}
                  <template v-if="row.anchorNick"> · {{ row.anchorNick }}</template>
                </span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="开播 - 结束" min-width="172">
          <template #default="{ row }">
            <div class="la__time">
              <span class="num">{{ shortDateTime(row.startAt) }}</span>
              <span class="la__sub num">
                {{ row.endAt ? shortDateTime(row.endAt) : '未结束' }}
              </span>
              <span
                v-if="row.windowMismatch"
                class="la__mismatch"
                title="场次起止时间与本地状态事件相差超过 10 分钟，详情里给出双值"
              >
                <el-icon><WarningFilled /></el-icon>
                时间不一致
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="时长" min-width="86">
          <template #default="{ row }">
            <span class="num" :class="{ 'la__short': isShort(row.durationMinutes) }">
              {{ formatDuration(row.durationMinutes) }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="消耗" min-width="96" align="right">
          <template #default="{ row }">
            <span class="num">{{ moneyCell(row, row.cost) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="GMV" min-width="96" align="right">
          <template #default="{ row }">
            <span class="num">{{ moneyCell(row, row.gmv) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="ROI" min-width="76" align="right">
          <template #default="{ row }">
            <span class="num">{{ roiCell(row, row.roi) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="净成交" min-width="96" align="right">
          <template #default="{ row }">
            <span class="num">{{ moneyCell(row, row.settleAmount) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="订单数" min-width="76" align="right">
          <template #default="{ row }">
            <span class="num">{{ countCell(row, row.payOrderCount) }}</span>
          </template>
        </el-table-column>

        <el-table-column label="状态" min-width="84">
          <template #default="{ row }">
            <span class="la__status">
              <i class="led" :class="statusDotClass(row.status)" />
              {{ row.statusLabel || row.status || '未知' }}
            </span>
          </template>
        </el-table-column>

        <template #empty>
          <el-empty
            v-if="!error"
            class="la__empty"
            :description="historyEmptyDescription"
            :image-size="64"
          >
            <p v-if="!loading" class="la__empty-hint">{{ historyEmptyHint }}</p>
            <el-button v-if="!loading" size="small" @click="reload">重新加载</el-button>
          </el-empty>
        </template>
      </el-table>

      <div class="la__pager">
        <el-pagination
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[10, 20, 50, 100]"
          :total="total"
          layout="total, sizes, prev, pager, next, jumper"
          small
          background
          @current-change="handlePageChange"
          @size-change="handleSizeChange"
        />
      </div>
    </section>

    <LiveSessionDrawer
      v-model="detailVisible"
      :session="activeRow"
      :advertiser-name="activeRow?.advertiserName || ''"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'

import DateRangePicker from '@/components/common/DateRangePicker.vue'
import QcUnavailable from '@/components/common/QcUnavailable.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import LiveSessionDrawer from '@/components/dashboard/LiveSessionDrawer.vue'
import { fetchLiveAnalysisSessions, fetchOverview } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import { PERIOD_OPTIONS } from '@/constants'
import { useAccountStore } from '@/stores/account'
import { addDays, formatDate, resolvePresetRange, todayOf } from '@/utils/dateRange'
import { formatMoney, formatNumber, formatRoi } from '@/utils/format'
import { InfoFilled, Lock, WarningFilled } from '@element-plus/icons-vue'

const accountStore = useAccountStore()

// 官方直播分析只含昨日及之前：日期上限固定为昨天，不含今天
const yesterdayText = () => formatDate(addDays(todayOf(), -1))

const clampToYesterday = (startDate, endDate) => {
  const limit = yesterdayText()
  let start = startDate
  let end = endDate
  let clamped = false
  if (end && end > limit) {
    end = limit
    clamped = true
  }
  if (start && end && start > end) {
    start = end
    clamped = true
  }
  return { startDate: start, endDate: end, clamped }
}

// 与素材库 / 商品库同一套 DateRangePicker 交互：昨天 / 最近7天 / 最近30天，
// 自定义区间由日历点选起止；默认「最近7天」，结束日固定为昨天
const DEFAULT_PERIOD = 'last7'
const defaultRange = (() => {
  const [start, end] = resolvePresetRange(DEFAULT_PERIOD) || []
  const range = clampToYesterday(start, end)
  return [range.startDate, range.endDate]
})()

const advertiserId = ref('')
const period = ref(DEFAULT_PERIOD)
const customRange = ref([...defaultRange])
const dateClamped = ref(false)
const datePresets = PERIOD_OPTIONS.filter((item) =>
  ['yesterday', 'last7', 'last30'].includes(item.value),
)

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const loading = ref(false)
const error = ref('')
const note = ref('')
const dataStatus = ref(null)

// 今日场次独立取数：列表接口本身支持 startDate=endDate=今天，
// 但历史区仍固定只到昨天，两者互不影响
const todayText = () => formatDate(todayOf())
const todayRows = ref([])
const todayTotal = ref(0)
const todayLoading = ref(false)
const todayError = ref('')
const todayDataStatus = ref(null)
const planCounts = ref({})
const planCountError = ref('')

const detailVisible = ref(false)
const activeRow = ref(null)

let loadSeq = 0
let todaySeq = 0

// ---------------- 历史场次的数据状态（local_only / 真实 40002） ----------------

const historyStatus = computed(() => dataStatus.value?.status || '')
// 场次发现来源：today_live（已切换）或 local_only（只剩本地观测）
const historyDiscovery = computed(() => dataStatus.value?.discovery || '')
const historyAccounts = computed(() => dataStatus.value?.accounts || [])
const historyAccountCount = computed(() => historyAccounts.value.length)
const deniedAccounts = computed(() =>
  historyAccounts.value.filter((item) => item.status === 'permission_denied'),
)
const localOnlyAccounts = computed(() =>
  historyAccounts.value.filter((item) => item.status === 'local_only'),
)
const historyEmptyState = computed(() => {
  if (rows.value.length) return 'none'
  if (historyStatus.value === 'local_only') return 'local_only'
  if (historyStatus.value === 'permission_denied') return 'permission'
  if (historyStatus.value === 'partial') return 'partial'
  return 'none'
})

const platformCodeText = computed(() =>
  dataStatus.value?.platformCode ? `code=${dataStatus.value.platformCode}` : '平台未返回错误码',
)
// local_only 用 message/hint 说明切换原因；真实 40002 才用 platformMessage
const statusMessageText = computed(
  () =>
    dataStatus.value?.message ||
    dataStatus.value?.platformMessage ||
    '接口未返回错误原文',
)
const statusHintText = computed(
  () =>
    dataStatus.value?.hint ||
    dataStatus.value?.message ||
    '已停用 v3 report/live_room/analysis/get，场次发现改由 today_live/room/get 负责',
)
const discoveryText = computed(() =>
  historyDiscovery.value === 'local_only'
    ? '仅本地观测（local_only）：历史无法回补'
    : 'today_live / room / get',
)

const accountLabel = (advertiserId) => {
  const account = accountStore.accounts.find((item) => item.advertiserId === advertiserId)
  return account?.name ? `${account.name}（${advertiserId}）` : advertiserId
}

// partial 的账户构成：只有真实 40002 才用「缺少权限」的说法
const partialHasDenied = computed(() => deniedAccounts.value.length > 0)
const partialTitle = computed(() =>
  partialHasDenied.value
    ? `部分账户缺少直播场次报表权限（${deniedAccounts.value.length}/${historyAccountCount.value}）`
    : `部分账户仅本地观测，无法回补（${localOnlyAccounts.value.length}/${historyAccountCount.value}）`,
)

// 有历史行时只给警示条；没有行时由专门的空态块/空态文案说明，避免重复
const historyAlert = computed(() => {
  const status = historyStatus.value
  if (!dataStatus.value || !rows.value.length) return null
  if (status === 'local_only') {
    return {
      type: 'warning',
      title: '历史场次仅本地观测，无法回补',
      desc: `以上 ${rows.value.length} 场来自本地已观测记录，可能不完整。${statusHintText.value}`,
    }
  }
  if (status === 'partial') {
    return {
      type: 'warning',
      title: partialTitle.value,
      desc: partialHasDenied.value
        ? `${deniedAccounts.value.map((item) => item.advertiserId).join('、')} 返回 40002：${statusMessageText.value}`
        : `部分账户历史场次仅本地观测：${statusHintText.value}`,
    }
  }
  if (status === 'permission_denied') {
    return {
      type: 'warning',
      title: '缺少直播场次报表权限',
      desc: `以上 ${rows.value.length} 场来自本地已观测记录，可能不完整。${statusMessageText.value}`,
    }
  }
  if (status === 'error') {
    return {
      type: 'error',
      title: '场次同步失败',
      desc: statusMessageText.value,
    }
  }
  return null
})

const historyEmptyDescription = computed(() => {
  if (loading.value) return '正在加载场次…'
  const status = historyStatus.value
  if (status === 'error') return '场次同步失败，暂无可展示场次'
  if (status === 'partial') return partialTitle.value
  if (status === 'unknown') return '尚无场次同步记录'
  return '所选范围内没有场次'
})

const historyEmptyHint = computed(() => {
  const status = historyStatus.value
  if (status === 'error') {
    return `接口原文：${statusMessageText.value}；空列表不代表消耗为 0。`
  }
  if (status === 'partial') {
    return partialHasDenied.value
      ? `无权限账户不会返回场次：${statusMessageText.value}`
      : statusHintText.value
  }
  if (status === 'unknown') return '场次由后台定时同步写入；尚无同步记录时列表为空。'
  return '场次由后台定时同步写入；接口正常返回但无数据不代表消耗为 0。可调整日期或账户后重试。'
})

// ---------------- 今日场次 ----------------

const todayStatus = computed(() => todayDataStatus.value?.status || '')
const todayLiveCount = computed(
  () => todayRows.value.filter((row) => String(row.status || '').toUpperCase() === 'LIVING').length,
)

const todayNotice = computed(() => {
  const meta = todayDataStatus.value
  if (!meta) return null
  const status = meta.status || ''
  if (status === 'local_only') {
    return {
      type: 'info',
      title: '场次发现已切换 today_live',
      desc: meta.hint || meta.message || '历史场次仅本地观测，今日场次由 today_live/room/get 实时补充。',
      retry: false,
    }
  }
  if (status === 'permission_denied') {
    // 这里只可能是 today_live / B 指标真实返回 40002，与已停用的 v3 报表无关
    const desc = [meta.hint, meta.platformMessage && `接口原文：${meta.platformMessage}`]
      .filter(Boolean)
      .join('；')
    return {
      type: 'warning',
      title: '今日场次接口无权限（40002）',
      desc: desc || 'today_live/room/get 返回 40002，需在千川开放平台确认对应接口权限后重试。',
      retry: true,
    }
  }
  if (status === 'partial') {
    return {
      type: 'warning',
      title: partialHasDenied.value
        ? '部分账户今日场次接口无权限'
        : '部分账户历史仅本地观测',
      desc: partialHasDenied.value
        ? `${deniedAccounts.value.map((item) => item.advertiserId).join('、')} 返回 40002；今日场次仍由 today_live/room/get 补充。`
        : '今日场次仍由 today_live/room/get 补充；历史场次仅本地观测，无法回补。',
      retry: true,
    }
  }
  if (status === 'error') {
    return {
      type: 'error',
      title: '今日场次同步失败',
      desc: meta.platformMessage || meta.message || '今日场次同步异常，见后台同步日志。',
      retry: true,
    }
  }
  return null
})

const todayEmptyHint = computed(() => {
  const status = todayStatus.value
  if (status === 'permission_denied') {
    return 'today_live/room/get 返回 40002 时今日场次取不到，需确认该接口权限；空列表不代表消耗为 0。'
  }
  if (status === 'error') {
    return '今日场次同步失败，见上方接口原文；可点击重试。'
  }
  return '今日场次由 today_live/room/get 定时写入；今日平台接口不返回可用消耗 / GMV / ROI，因此不展示金额。空列表不代表消耗为 0。'
})

const planCountOf = (row) => {
  const value = planCounts.value[row.advertiserId]
  return value === undefined ? null : value
}

const planCountReason = computed(() =>
  planCountError.value
    ? `账户在投计划数读取失败：${planCountError.value}`
    : '账户在投计划数接口（/dashboard/overview）未返回该账户数值；场次级计划数（room_delivery）暂未提供',
)

// 在投计划数取账户汇总同源字段 activePlanCount；今日场次接口没有场次级计划数，不自行推算
const loadPlanCounts = async (items, seq) => {
  const advertiserIds = [...new Set(items.map((item) => item.advertiserId).filter(Boolean))]
  if (!advertiserIds.length) {
    planCounts.value = {}
    planCountError.value = ''
    return
  }
  try {
    const data = await fetchOverview(
      {
        advertiserIds: advertiserIds.join(','),
        promotionScope: 'live',
        period: 'today',
      },
      { silent: true },
    )
    if (seq !== todaySeq) return
    const counts = {}
    for (const account of data.accounts || []) {
      const value = account.activePlanCount
      if (value !== null && value !== undefined && Number.isFinite(Number(value))) {
        counts[account.advertiserId] = Number(value)
      }
    }
    planCounts.value = counts
    planCountError.value = ''
  } catch (err) {
    if (seq !== todaySeq) return
    planCounts.value = {}
    planCountError.value = describeApiError(err)
  }
}

const loadToday = async () => {
  const seq = ++todaySeq
  todayLoading.value = true
  todayError.value = ''
  try {
    const data = await fetchLiveAnalysisSessions(
      {
        advertiserId: advertiserId.value || undefined,
        startDate: todayText(),
        endDate: todayText(),
        page: 1,
        pageSize: 50,
      },
      { silent: true },
    )
    if (seq !== todaySeq) return
    todayRows.value = (data.items || []).map((item) => ({
      ...item,
      rowKey: `today-${item.advertiserId}-${item.roomId}-${item.startAt || ''}`,
    }))
    todayTotal.value = Number(data.total || 0)
    todayDataStatus.value = data.dataStatus || null
    loadPlanCounts(todayRows.value, seq)
  } catch (err) {
    if (seq !== todaySeq) return
    todayRows.value = []
    todayTotal.value = 0
    todayDataStatus.value = null
    planCounts.value = {}
    todayError.value = describeApiError(err)
  } finally {
    if (seq === todaySeq) todayLoading.value = false
  }
}

const dateParams = computed(() => {
  let range = null
  if (period.value === 'custom') {
    const [startDate, endDate] = customRange.value || []
    if (startDate && endDate) range = [startDate, endDate]
  } else {
    range = resolvePresetRange(period.value)
  }
  if (!range) range = defaultRange
  // 兜底：任何路径都不允许把今天带进请求
  const clamped = clampToYesterday(range[0], range[1])
  return { startDate: clamped.startDate, endDate: clamped.endDate }
})

const load = async () => {
  const seq = ++loadSeq
  loading.value = true
  error.value = ''
  note.value = ''
  try {
    const data = await fetchLiveAnalysisSessions(
      {
        // 空值不传：后端按当前账号可见的全部账户返回，传空串会被当成指定账户
        advertiserId: advertiserId.value || undefined,
        ...dateParams.value,
        page: page.value,
        pageSize: pageSize.value,
      },
      { silent: true },
    )
    if (seq !== loadSeq) return
    rows.value = (data.items || []).map((item) => ({
      ...item,
      rowKey: `${item.advertiserId}-${item.roomId}-${item.startAt || ''}`,
    }))
    total.value = Number(data.total || 0)
    if (data.page) page.value = Number(data.page)
    if (data.pageSize) pageSize.value = Number(data.pageSize)
    note.value = Array.isArray(data.notes) ? data.notes.join('；') : data.notes || ''
    dataStatus.value = data.dataStatus || null
  } catch (err) {
    if (seq !== loadSeq) return
    rows.value = []
    total.value = 0
    dataStatus.value = null
    error.value = describeApiError(err)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

// 刷新同时更新今日与历史：今日场次是独立分区，不能因为历史日期上限而漏刷
const reload = () => {
  load()
  loadToday()
}

const handleAccountChange = () => {
  page.value = 1
  load()
  loadToday()
}

const handleDateChange = ({ period: nextPeriod, startDate, endDate }) => {
  period.value = nextPeriod
  if (nextPeriod === 'custom' && startDate && endDate) {
    const range = clampToYesterday(startDate, endDate)
    customRange.value = [range.startDate, range.endDate]
    dateClamped.value = range.clamped
  } else {
    dateClamped.value = false
  }
  page.value = 1
  load()
}

const handlePageChange = (nextPage) => {
  page.value = nextPage
  load()
}

const handleSizeChange = (nextSize) => {
  pageSize.value = nextSize
  page.value = 1
  load()
}

const openDetail = (row) => {
  activeRow.value = row
  detailVisible.value = true
}

// 指标单元格：hasMetrics=false / null 显示「-」，绝不显示 0
const moneyCell = (row, value) => {
  if (!row.hasMetrics || value === null || value === undefined || value === '') return '-'
  return `¥${formatMoney(value)}`
}

const roiCell = (row, value) => {
  if (!row.hasMetrics || value === null || value === undefined || value === '') return '-'
  return formatRoi(value)
}

const countCell = (row, value) => {
  if (!row.hasMetrics || value === null || value === undefined || value === '') return '-'
  return formatNumber(value)
}

const shortDateTime = (text) => {
  const raw = String(text || '')
  if (!raw) return '-'
  // 后端给的是北京时间 "YYYY-MM-DD HH:MM:SS"，列表里只保留 月-日 时:分
  return raw.length >= 16 ? `${raw.slice(5, 10)} ${raw.slice(11, 16)}` : raw
}

const fullDateTime = (text) => {
  const raw = String(text || '')
  return raw.length >= 16 ? raw.slice(0, 16) : raw || '-'
}

const isShort = (minutes) => Number(minutes) < 10

const formatDuration = (minutes) => {
  const value = Number(minutes)
  if (!Number.isFinite(value) || value <= 0) return '-'
  if (value < 60) return `${Math.round(value)} 分钟`
  let hours = Math.floor(value / 60)
  let rest = Math.round(value - hours * 60)
  if (rest === 60) {
    hours += 1
    rest = 0
  }
  return rest ? `${hours} 小时 ${rest} 分` : `${hours} 小时`
}

const STATUS_DOT = {
  LIVING: '',
  END: 'led--off',
  PAUSE: 'led--warning',
  PREPARING: 'led--warning',
}
const statusDotClass = (status) => STATUS_DOT[status] || 'led--off'

onMounted(() => {
  load()
  loadToday()
})
</script>

<style scoped>
.la__caliber {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 14px;
  padding: 10px 14px;
  border: 1px solid rgba(162, 98, 0, 0.36);
  border-left: 3px solid var(--qc-warning);
  border-radius: var(--qc-radius);
  background: var(--qc-warning-soft);
}

.la__caliber-icon {
  margin-top: 2px;
  color: var(--qc-warning);
  flex: none;
}

.la__caliber-title {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.5;
  color: var(--qc-warning);
}

.la__caliber-desc {
  margin: 3px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

.la__filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
  padding: 2px 0 12px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--qc-line);
}

.la__filter {
  display: flex;
  align-items: center;
  gap: 8px;
}

.la__label {
  font-size: 12px;
  color: var(--qc-ink-3);
}

.la__scope-hint {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--qc-warning);
}

.la__account {
  width: 220px;
}

.la__option-hint {
  margin-left: 8px;
  font-size: 11px;
  color: var(--qc-danger);
}

.la__hint {
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.la__refresh {
  margin-left: auto;
}

.la__alert {
  margin-bottom: 12px;
}

.la__alert-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
}

.la__panel {
  overflow: hidden;
}

.la__table :deep(.el-table__row) {
  cursor: pointer;
}

.la__account-cell,
.la__time {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.la__account-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink);
}

.la__room {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.la__room-text {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.la__room-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink);
  line-height: 1.4;
}

.la__sub {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--qc-ink-3);
}

.la__mismatch {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  align-self: flex-start;
  margin-top: 3px;
  padding: 0 6px;
  border: 1px solid rgba(179, 38, 30, 0.4);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-danger-soft);
  color: var(--qc-danger);
  font-size: 11px;
  font-weight: 700;
  line-height: 17px;
  white-space: nowrap;
}

.la__short {
  color: var(--qc-warning);
}

.la__status {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}

.la__empty-hint {
  max-width: 520px;
  margin: 0 0 10px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.la__pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 12px;
}

/* ---------------- 今日在播 / 今日场次 ---------------- */

.la__today {
  margin-bottom: 14px;
  overflow: hidden;
}

.la__today-meta {
  display: flex;
  align-items: center;
  gap: 10px;
}

.la__live-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 8px;
  border: 1px solid rgba(31, 138, 92, 0.35);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-success-soft);
  color: var(--qc-success);
  font-size: 11.5px;
  font-weight: 700;
  line-height: 19px;
  white-space: nowrap;
}

.la__today-hint {
  margin: 0;
  padding: 8px 12px 0;
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--qc-ink-3);
}

.la__today-more {
  margin: 0;
  padding: 8px 12px 10px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.la__th-help {
  border-bottom: 1px dashed var(--qc-ink-3);
  cursor: help;
}

.la__alert-text {
  flex: 1;
  min-width: 200px;
  line-height: 1.7;
  word-break: break-word;
}

/* ---------------- 无权限 / 部分无权限空态 ---------------- */

.la__denied {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  margin: 0;
  padding: 22px 24px 24px;
  border-top: 1px solid var(--qc-line);
  background: var(--qc-inset);
}

.la__denied--partial {
  background: var(--qc-warning-soft);
}

.la__denied--local {
  background: var(--qc-inset);
}

.la__denied--local .la__denied-icon {
  color: var(--qc-ink-3);
}

.la__denied-icon {
  font-size: 22px;
  color: var(--qc-danger);
}

.la__denied--partial .la__denied-icon {
  color: var(--qc-warning);
}

.la__denied-title {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  color: var(--qc-ink);
}

.la__denied-desc {
  max-width: 760px;
  margin: 0;
  font-size: 12.5px;
  line-height: 1.75;
  color: var(--qc-ink-2);
}

.la__denied-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-width: 860px;
  margin: 2px 0;
  font-size: 12px;
}

.la__denied-meta div {
  display: flex;
  gap: 10px;
  min-width: 0;
}

.la__denied-meta dt {
  flex: none;
  width: 56px;
  color: var(--qc-ink-3);
}

.la__denied-meta dd {
  margin: 0;
  color: var(--qc-ink-2);
}

.la__denied-message {
  word-break: break-all;
}

.la__denied-list {
  max-width: 860px;
  margin: 0;
  padding-left: 18px;
  font-size: 11.5px;
  line-height: 1.8;
  color: var(--qc-ink-3);
}

.la__denied-list li {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

@media (max-width: 1100px) {
  .la__account {
    width: 180px;
  }

  .la__refresh {
    margin-left: 0;
  }
}
</style>
