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
          表中「—」表示本场指标未就绪或平台未返回可用指标，不代表 0；
          平台返回 0 但待核验的场次单独标注，不当真实消耗。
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
      </div>
      <span class="la__hint">
        按北京日切 · 默认今天 · 默认按开播时间倒序 · 默认每页 10 条
      </span>
      <div class="la__refresh-group">
        <span
          v-if="refreshMode === 'manual' && snapshotLabel"
          class="la__snapshot"
          data-testid="live-analysis-snapshot-at"
        >
          {{ snapshotLabel }}
        </span>
        <div class="la__filter">
          <span class="la__label">刷新间隔</span>
          <el-select
            v-model="refreshMode"
            class="la__refresh-select"
            size="small"
            data-testid="live-analysis-refresh-mode"
          >
            <el-option
              v-for="item in REFRESH_OPTIONS"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            />
          </el-select>
        </div>
        <el-button class="la__refresh" size="small" :loading="loading" @click="reload">
          刷新
        </el-button>
      </div>
    </div>

    <!-- 场次列表：今天与历史共用同一张表，由日期筛选决定范围 -->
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
      v-else-if="syncErrorAlert"
      class="la__alert"
      type="error"
      :closable="false"
      show-icon
      title="场次同步失败"
      data-testid="live-analysis-sync-error"
    >
      <div class="la__alert-body">
        <span class="la__alert-text">{{ syncErrorAlert }}</span>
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
      v-else-if="note && historyEmptyState === 'none' && !isTodayRange"
      class="la__alert"
      type="info"
      :closable="false"
      show-icon
      :title="note"
    />

    <section class="panel la__panel">
      <div class="panel__head">
        <h2 class="panel__title">直播场次</h2>
        <span
          v-if="liveCount"
          class="la__live-tag"
          title="当前页正在直播的场次数"
          data-testid="live-analysis-live-count"
        >
          <i class="led" />
          直播中 {{ liveCount }}
        </span>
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
          把日期切到今天即可查看今日场次。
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
          接口对所选账户返回 40002 无权限，所选范围内的场次暂时取不到。
          这不代表没有场次，也不代表消耗为 0；可切换账户或日期范围后重试。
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
              <!-- 在播场次的头像加一圈缓慢呼吸的绿色描边，结束的场次不加 -->
              <span class="la__avatar" :class="{ 'is-live': isLiveRow(row) }">
                <RoomAvatar
                  size="md"
                  :src="row.awemeAvatar || row.roomCover"
                  :name="roomNameOf(row)"
                />
              </span>
              <div class="la__room-text">
                <span class="la__room-title" :title="roomNameOf(row)">
                  {{ roomNameOf(row) }}
                </span>
                <span class="la__sub mono">
                  roomId {{ row.roomId }}
                  <template v-if="row.anchorNick"> · {{ row.anchorNick }}</template>
                </span>
                <!-- 轻量标识：有商品维度 / 有人群数据才显示，没有就整行不占位 -->
                <span
                  v-if="row.productCount > 0 || row.audienceAvailable"
                  class="la__flags"
                  data-testid="live-session-flags"
                >
                  <span
                    v-if="row.productCount > 0"
                    class="la__flag"
                    :title="`本场有 ${row.productCount} 个商品维度记录，详情里可看商品表`"
                  >
                    商品 {{ row.productCount }}
                  </span>
                  <span
                    v-if="row.audienceAvailable"
                    class="la__flag"
                    title="本场有直播间人群数据（城市 / 性别 / 年龄）"
                  >
                    人群
                  </span>
                </span>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="直播时间" min-width="200">
          <template #default="{ row }">
            <div class="la__time">
              <span class="la__time-text num">
                <span>{{ shortDateTime(row.startAt) }}</span>
                <span class="la__time-sep">—</span>
                <span v-if="isLiveRow(row)" class="la__live-now">直播中</span>
                <span v-else>{{ row.endAt ? shortDateTime(row.endAt) : '未结束' }}</span>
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
            <span class="num" :class="{ 'la__short': isShort(durationOf(row)) }">
              {{ formatDuration(durationOf(row)) }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="消耗" min-width="110" align="right">
          <template #default="{ row }">
            <LiveSessionMetricCell :row="row" field="cost" format="money" show-badge />
          </template>
        </el-table-column>

        <el-table-column label="GMV" min-width="106" align="right">
          <template #default="{ row }">
            <LiveSessionMetricCell :row="row" field="gmv" format="money" />
          </template>
        </el-table-column>

        <el-table-column label="ROI" min-width="86" align="right">
          <template #default="{ row }">
            <LiveSessionMetricCell :row="row" field="roi" format="roi" />
          </template>
        </el-table-column>

        <el-table-column label="净成交" min-width="106" align="right">
          <template #default="{ row }">
            <LiveSessionMetricCell :row="row" field="settleAmount" format="money" />
          </template>
        </el-table-column>

        <el-table-column label="订单数" min-width="86" align="right">
          <template #default="{ row }">
            <LiveSessionMetricCell :row="row" field="payOrderCount" format="number" />
          </template>
        </el-table-column>

        <template #empty>
          <el-empty
            v-if="!error"
            class="la__empty"
            :description="emptyDescription"
            :image-size="64"
          >
            <p v-if="!loading" class="la__empty-hint">{{ emptyHint }}</p>
            <el-button v-if="!loading" size="small" @click="reload">
              {{ manualPending ? '刷新获取' : '重新加载' }}
            </el-button>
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
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import DateRangePicker from '@/components/common/DateRangePicker.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import LiveSessionDrawer from '@/components/dashboard/LiveSessionDrawer.vue'
import LiveSessionMetricCell from '@/components/dashboard/LiveSessionMetricCell.vue'
import { fetchLiveAnalysisSessions } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import { PERIOD_OPTIONS } from '@/constants'
import { useAccountStore } from '@/stores/account'
import { formatDate, resolvePresetRange, todayOf } from '@/utils/dateRange'
import { InfoFilled, Lock, WarningFilled } from '@element-plus/icons-vue'

const accountStore = useAccountStore()

// 今天与历史共用同一张表：日期筛选决定范围，默认今天；
// 含今天的区间需要自动刷新（正在播的行结束时间、时长、状态都随现在变化）
const todayText = () => formatDate(todayOf())
const DEFAULT_PERIOD = 'today'
const defaultRange = (() => {
  const [start, end] = resolvePresetRange(DEFAULT_PERIOD) || [todayText(), todayText()]
  return [start, end]
})()

const advertiserId = ref('')
const period = ref(DEFAULT_PERIOD)
const customRange = ref([...defaultRange])
// 预设顺序：今天 / 昨天 / 最近7天 / 最近30天；自定义由日历点选
const datePresets = PERIOD_OPTIONS.filter((item) =>
  ['today', 'yesterday', 'last7', 'last30'].includes(item.value),
)

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const loading = ref(false)
const error = ref('')
const note = ref('')
const dataStatus = ref(null)
// 实时时钟：含今天的区间里，正在播的场次时长按这个时间现算
const nowMs = ref(Date.now())

const detailVisible = ref(false)
const activeRow = ref(null)

let loadSeq = 0
let loadInFlight = null
let pollTimer = null

// ---------------- 刷新档位（默认手动）与本地快照 ----------------
// 手动档不自动请求列表接口，只展示「上次成功取数」的快照；档位与快照都按账户+区间+分页隔离
const REFRESH_STORAGE_KEY = 'qc_live_analysis_refresh_interval'
const SNAPSHOT_PREFIX = 'qc_live_analysis_snapshot:'
const REFRESH_OPTIONS = [
  { value: 'manual', label: '手动刷新', ms: 0 },
  { value: '10m', label: '10 分钟', ms: 10 * 60 * 1000 },
  { value: '30m', label: '30 分钟', ms: 30 * 60 * 1000 },
]

// 刷新页面后保留上次选择；脏值/隐私模式读不到时回落到手动
const readRefreshMode = () => {
  try {
    const saved = localStorage.getItem(REFRESH_STORAGE_KEY)
    return REFRESH_OPTIONS.some((item) => item.value === saved) ? saved : 'manual'
  } catch {
    return 'manual'
  }
}

const refreshMode = ref(readRefreshMode())
const refreshIntervalMs = computed(
  () => REFRESH_OPTIONS.find((item) => item.value === refreshMode.value)?.ms || 0,
)
// 当前 key 的上次成功取数时间与来源（manual / auto）
const snapshotAt = ref(0)
const snapshotSource = ref('')
const clockText = (ms) =>
  ms ? new Date(ms).toLocaleTimeString('zh-CN', { hour12: false }) : ''
const snapshotLabel = computed(() =>
  snapshotAt.value
    ? `${snapshotSource.value === 'manual' ? '上次手动刷新' : '上次更新'} ${clockText(snapshotAt.value)}`
    : '',
)
// 手动档且该 key 还没有任何成功取数：显示「尚未刷新」空态，绝不自动请求
const manualPending = computed(
  () =>
    refreshMode.value === 'manual' &&
    !snapshotAt.value &&
    !rows.value.length &&
    !loading.value &&
    !error.value,
)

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
  // 今天没有场次是正常空态，不能套用「历史仅本地观测 / 无权限」这类历史说明
  if (isTodayRange.value) return 'none'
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
  // 今天不是历史回补口径：除了同步失败，不套用本地观测 / 无权限说明
  if (isTodayRange.value && status !== 'error') return null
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

const emptyDescription = computed(() => {
  if (manualPending.value) return '尚未刷新，点击刷新获取数据'
  if (loading.value) return '正在加载场次…'
  if (historyStatus.value === 'error') return '场次同步失败，暂无可展示场次'
  if (isTodayRange.value) return '今日暂无场次'
  const status = historyStatus.value
  if (status === 'partial') return partialTitle.value
  if (status === 'unknown') return '尚无场次同步记录'
  return '所选范围内没有场次'
})

const emptyHint = computed(() => {
  if (manualPending.value) {
    return '当前为「手动刷新」档：页面不会自动请求接口，点右上角「刷新」才会取数。'
  }
  if (historyStatus.value === 'error') {
    return `接口原文：${statusMessageText.value}；空列表不代表消耗为 0。`
  }
  if (isTodayRange.value) {
    return '今日场次由 today_live/room/get 定时写入，平台侧可能有延迟；空列表不代表消耗为 0，可稍后点「刷新」。'
  }
  const status = historyStatus.value
  if (status === 'partial') {
    return partialHasDenied.value
      ? `无权限账户不会返回场次：${statusMessageText.value}`
      : statusHintText.value
  }
  if (status === 'unknown') return '场次由后台定时同步写入；尚无同步记录时列表为空。'
  return '场次由后台定时同步写入；接口正常返回但无数据不代表消耗为 0。可调整日期或账户后重试。'
})

// 同步失败要单独给红色横幅 + 重试（即使一行都没有），不能用空态暗示「没有场次」
const syncErrorAlert = computed(() =>
  !error.value && !rows.value.length && historyStatus.value === 'error'
    ? statusMessageText.value
    : '',
)

// ---------------- 日期范围与实时行 ----------------

const dateParams = computed(() => {
  let range = null
  if (period.value === 'custom') {
    const [startDate, endDate] = customRange.value || []
    if (startDate && endDate) range = [startDate, endDate]
  } else {
    range = resolvePresetRange(period.value)
  }
  if (!range) range = defaultRange
  return { startDate: range[0], endDate: range[1] }
})

const isTodayRange = computed(() => {
  const today = todayText()
  return dateParams.value.startDate === today && dateParams.value.endDate === today
})

// 正在播：状态 LIVING 一律按直播中展示，结束时间与时长随现在变化
const isLiveRow = (row) => String(row?.status || '').toUpperCase() === 'LIVING'

const beijingMs = (text) => {
  const raw = String(text || '').trim()
  if (!raw) return null
  const normalized = raw.includes('T') ? raw : raw.replace(' ', 'T')
  const withZone = /[zZ]|[+-]\d{2}:?\d{2}$/.test(normalized) ? normalized : `${normalized}+08:00`
  const ms = Date.parse(withZone)
  return Number.isNaN(ms) ? null : ms
}

// 直播中的行按「现在 − 开播时间」现算，已结束的行用后端时长
const durationOf = (row) => {
  if (!isLiveRow(row)) return row?.durationMinutes
  const start = beijingMs(row?.startAt)
  if (start === null) return row?.durationMinutes
  return Math.max((nowMs.value - start) / 60000, 0)
}

const liveCount = computed(() => rows.value.filter((row) => isLiveRow(row)).length)

const load = async (manual = false) => {
  // 自动轮询时上一轮还没返回就复用在途请求，不叠发；
  // 手动刷新 / 翻页 / 换日期不能被在途请求吞掉，等它结束后再发一次
  if (loadInFlight) {
    if (!manual) return loadInFlight
    try {
      await loadInFlight
    } catch {
      /* 上一轮失败已由它自己写入错误提示 */
    }
  }
  loadInFlight = (async () => {
    const seq = ++loadSeq
    loading.value = true
    error.value = ''
    note.value = ''
    nowMs.value = Date.now()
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
      // 成功才写快照：手动档下次进来直接读它，失败时保留旧快照
      writeSnapshot(manual ? 'manual' : 'auto')
    } catch (err) {
      if (seq !== loadSeq) return
      // 失败保留上一次成功的数据（缓存也在），只把错误提示叠在上方
      error.value = describeApiError(err)
    } finally {
      if (seq === loadSeq) {
        loading.value = false
        nowMs.value = Date.now()
      }
    }
  })()
  try {
    await loadInFlight
  } finally {
    loadInFlight = null
  }
}

// 刷新 / 换账户 / 换日期都只走同一个列表接口，不再有独立的今日分区请求
const reload = () => load(true)

// 换账户 / 换日期 / 翻页 / 换页长：手动档不请求接口，只切到对应快照
const handleAccountChange = () => {
  page.value = 1
  refreshByMode()
}

const handleDateChange = ({ period: nextPeriod, startDate, endDate }) => {
  period.value = nextPeriod
  if (nextPeriod === 'custom' && startDate && endDate) {
    customRange.value = [startDate, endDate]
  }
  page.value = 1
  refreshByMode()
}

const handlePageChange = (nextPage) => {
  page.value = nextPage
  refreshByMode()
}

const handleSizeChange = (nextSize) => {
  pageSize.value = nextSize
  page.value = 1
  refreshByMode()
}

const openDetail = (row) => {
  activeRow.value = row
  detailVisible.value = true
}

// 直播间展示名：标题优先，其次抖音号昵称，都没有时用统一占位（不暴露 room_id 当标题）
const roomNameOf = (row) => row?.roomTitle || row?.awemeName || '直播间'

const shortDateTime = (text) => {
  const raw = String(text || '')
  if (!raw) return '-'
  // 后端给的是北京时间 "YYYY-MM-DD HH:MM:SS"，列表里只保留 月-日 时:分
  return raw.length >= 16 ? `${raw.slice(5, 10)} ${raw.slice(11, 16)}` : raw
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

// ---------------- 自动刷新与本地快照 ----------------

// 手动档不建定时器；10/30 分钟档页面切到后台时跳过本轮，回到前台补一次
const stopPolling = () => {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

const startPolling = () => {
  stopPolling()
  if (!refreshIntervalMs.value) return
  pollTimer = setInterval(() => {
    if (document.hidden) return
    load()
  }, refreshIntervalMs.value)
}

// 缓存键按账户 + 区间 + 分页隔离：换筛选条件各自读自己的快照
const snapshotKey = () => {
  const { startDate, endDate } = dateParams.value
  return [
    SNAPSHOT_PREFIX,
    advertiserId.value || 'all',
    startDate || '',
    endDate || '',
    page.value,
    pageSize.value,
  ].join('|')
}

const writeSnapshot = (source) => {
  const savedAt = Date.now()
  snapshotAt.value = savedAt
  snapshotSource.value = source
  try {
    sessionStorage.setItem(
      snapshotKey(),
      JSON.stringify({
        savedAt,
        source,
        rows: rows.value,
        total: total.value,
        note: note.value,
        dataStatus: dataStatus.value,
      }),
    )
  } catch {
    /* 超出 sessionStorage 配额时退化为仅本页内存快照，不影响展示 */
  }
}

// 手动档唯一的数据来源：读该 key 上次成功取数的快照，不触达接口
const restoreSnapshot = () => {
  let data = null
  try {
    const raw = sessionStorage.getItem(snapshotKey())
    data = raw ? JSON.parse(raw) : null
  } catch {
    data = null
  }
  error.value = ''
  note.value = ''
  dataStatus.value = null
  if (!data) {
    rows.value = []
    total.value = 0
    snapshotAt.value = 0
    snapshotSource.value = ''
    return
  }
  rows.value = Array.isArray(data.rows) ? data.rows : []
  total.value = Number(data.total || 0)
  note.value = data.note || ''
  dataStatus.value = data.dataStatus || null
  snapshotAt.value = Number(data.savedAt || 0)
  snapshotSource.value = data.source || ''
  nowMs.value = Date.now()
}

// 手动档：不请求接口，只回读快照；10/30 分钟档：维持自动刷新
const refreshByMode = () => {
  if (refreshMode.value === 'manual') restoreSnapshot()
  else load(true)
}

// 切档立即生效：手动档停掉定时器且不再补请求，自动档重新起表并先取一轮
watch(refreshMode, (value) => {
  try {
    localStorage.setItem(REFRESH_STORAGE_KEY, value)
  } catch {
    /* 隐私模式下写不进去不影响本次会话 */
  }
  if (value === 'manual') {
    stopPolling()
    return
  }
  startPolling()
  load(true)
})

const onVisibilityChange = () => {
  if (document.hidden) return
  // 手动档回到前台不补请求，只保留上次快照
  if (refreshMode.value === 'manual') return
  load()
}

onMounted(() => {
  if (refreshMode.value === 'manual') restoreSnapshot()
  else load()
  startPolling()
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onUnmounted(() => {
  stopPolling()
  document.removeEventListener('visibilitychange', onVisibilityChange)
  loadSeq += 1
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

/* 手动档：标出快照的取数时间，避免把旧数据当实时 */
.la__snapshot {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.la__refresh-group {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-left: auto;
}

.la__refresh-select {
  width: 108px;
}

.la__refresh {
  margin-left: 0;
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

/* 在播头像的呼吸描边：用主题绿色，低强度、2 秒一轮，不抢数字的注意力 */
.la__avatar {
  position: relative;
  display: inline-flex;
  flex: none;
  border-radius: 8px;
}

.la__avatar.is-live::after {
  content: '';
  position: absolute;
  inset: -3px;
  border-radius: 11px;
  /* 老浏览器不支持 color-mix 时退回主题绿实色，靠透明度实现低强度呼吸 */
  border: 1.5px solid var(--qc-success);
  border-color: color-mix(in srgb, var(--qc-success) 55%, transparent);
  pointer-events: none;
  animation: la-avatar-breathe 2s ease-in-out infinite;
}

@keyframes la-avatar-breathe {
  0%,
  100% {
    opacity: 0.9;
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--qc-success) 24%, transparent);
  }

  50% {
    opacity: 0.45;
    box-shadow: 0 0 0 5px color-mix(in srgb, var(--qc-success) 0%, transparent);
  }
}

/* 关闭动画时保留静态描边，仍然一眼能认出在播场次 */
@media (prefers-reduced-motion: reduce) {
  .la__avatar.is-live::after {
    animation: none;
    opacity: 0.75;
  }
}

.la__time-text {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 400;
  line-height: 1.5;
  color: var(--qc-ink);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.la__time-sep {
  color: var(--qc-ink-3);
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

/* 商品 / 人群标识：只占一小行，不撑宽直播间列 */
.la__flags {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 1px;
}

.la__flag {
  padding: 0 5px;
  border: 1px solid var(--qc-line);
  border-radius: 999px;
  background: var(--qc-inset);
  font-size: 10px;
  line-height: 15px;
  color: var(--qc-ink-2);
  white-space: nowrap;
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

/* ---------------- 直播中标记 ---------------- */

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

.la__live-now {
  color: var(--qc-success);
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
