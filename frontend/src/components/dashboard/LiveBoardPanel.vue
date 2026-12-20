<template>
  <section class="live-board panel">
    <div class="panel__head live-board__head">
      <div class="live-board__title">
        <h2 class="panel__title">直播间实时大屏</h2>
        <span class="tag-soft">
          <QcUnavailable
            v-if="boardUnavailable"
            :value="null"
            :reason="board.notes?.reason || '本次取数超时或失败，且该账户范围还没有成功过的数据'"
            kind="snapshot"
          />
          <template v-else>{{ rooms.length }} 个直播间</template>
        </span>
        <span v-if="selectedIds.length" class="live-board__filter-note">
          已选 {{ rooms.length }}/{{ allRooms.length }}
        </span>
        <span class="live-board__meta">
          状态探测 {{ statusProbeText }} · 素材快照 {{ sampleText }}
          <template v-if="board.generatedAt"> · 数据截至 {{ formatUtcDateTime(board.generatedAt) }}</template>
        </span>
      </div>
      <div class="live-board__actions">
        <span
          v-if="roundSkip"
          class="live-board__skip"
          data-testid="live-board-round-skip"
        >
          本轮跳过，稍后重试<template v-if="roundSkip.seconds">（约 {{ roundSkip.seconds }}s）</template>
          <el-tooltip
            v-if="roundSkip.reason"
            :content="roundSkip.reason"
            placement="top"
            :show-after="120"
          >
            <el-icon class="live-board__skip-help"><InfoFilled /></el-icon>
          </el-tooltip>
        </span>
        <span class="live-board__countdown">{{ countdownText }}</span>
        <el-popover placement="bottom-end" :width="440" trigger="click" popper-class="lb-caliber-pop">
          <template #reference>
            <el-button size="small" text>数据口径</el-button>
          </template>
          <div class="lb-caliber">
            <p class="lb-caliber__title">千川直播大屏「数据口径统计说明」原文</p>
            <p class="lb-caliber__premise">仅统计全域推广期间的直播间数据，以下场景是正常的：</p>
            <ol class="lb-caliber__list">
              <li>直播时间大于全域投放时间时，未投放期间的直播 GMV 不计入全域推广累计成交金额。</li>
              <li>直播间有其他品牌广告投放时，品牌 GMV 不计入全域推广数据（投放账号可能是非千川账号、未绑定全域投放的其他广告主账号）。</li>
              <li>在直播间加购、关播后才支付的订单，罗盘会归给这个直播间；千川按全域推广期间统计，下播后成交无法计入（含抖音号粒度和直播间粒度）。</li>
            </ol>
            <p class="lb-caliber__title">我们字段的对应关系</p>
            <ul class="lb-caliber__list">
              <li>整体成交 / 1h 退款率：账户级 OVERALL_ROI_LIVE_AWEME，本场 = 开播所在整点 → 现在（跨天整段累计，含昨日），只含全域推广期间，未投放时段与其他品牌 GMV 天然不计入。</li>
              <li>消耗 / 1h 净成交 / 净成交 ROI：同一 topic 的账户级汇总；「1h 净成交」是 1 小时归因窗口的累计，不是滚动 60 分钟增量。</li>
              <li>素材排行只含直播视频素材与直播间画面，商品素材（乘方商品）不计入。</li>
              <li>此前不一致并已修正：整体成交与退款率原取账户当日累计（会带上未投放时段），现改为本场。</li>
              <li>接口拿不到、暂不实现：GPM、曝光观看率、实时在线人数、评论区数据等大屏运营指标不在开放接口内。</li>
            </ul>
          </div>
        </el-popover>
        <el-button size="small" :icon="Refresh" :loading="loading" @click="load(true)">刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="errorMessage"
      class="live-board__alert"
      type="warning"
      :closable="false"
      show-icon
      :title="alertTitle"
      :description="errorMessage"
    />

    <div class="panel__body">
      <div v-if="loading && !rooms.length" v-loading="true" class="live-board__loading">
        正在汇总在播直播间…
      </div>

      <div v-else-if="!rooms.length" class="live-board__empty">
        <el-icon class="live-board__empty-icon"><VideoCamera /></el-icon>
        <p class="live-board__empty-title">
          {{
            boardUnavailable
              ? '暂无可用快照，请稍后重试'
              : selectedIds.length
                ? '选中的直播间已不在播'
                : '当前没有正在直播的直播间'
          }}
        </p>
        <p class="live-board__empty-desc">
          <template v-if="boardUnavailable">
            本次取数超时或失败，且该账户范围还没有成功过的数据；这不是「直播间全空」，
            请稍后点「刷新」重试。
          </template>
          <template v-else-if="selectedIds.length">
            刷新后已下播或读取失败的直播间不再展示，可在上方选择器重新选择。
          </template>
          <template v-else>
            只有投放状态为「投放中（DELIVERY_OK）」或「日预算已耗尽（ADVERTISER_OFFLINE_BUDGET）」的账户才会出现在这里。
            若确认正在直播，可能是状态探测失败，可点「刷新」重试。
          </template>
        </p>
        <ul v-if="skipped.length" class="live-board__skipped">
          <li v-for="item in skipped" :key="item.advertiserId">
            {{ item.advertiserName || item.advertiserId }}：{{ item.reason }}
          </li>
        </ul>
      </div>

      <div
        v-else
        class="live-board__scroll"
        :class="{ 'live-board__scroll--limited': rooms.length > 2 }"
      >
        <div class="live-board__grid">
        <article
          v-for="room in rooms"
          :key="room.advertiserId"
          class="lb-card"
          :class="{ 'lb-card--budget': room.budgetExhausted }"
        >
          <header class="lb-card__head">
            <div class="lb-card__ident">
              <RoomAvatar
                :src="room.awemeAvatar || room.roomAvatar"
                :name="room.roomTitle || room.anchorName || room.advertiserName"
              />
              <div class="lb-card__ident-text">
                <div class="lb-card__name">{{ room.advertiserName || '未知账户' }}</div>
                <div class="lb-card__sub">
                  {{ room.anchorName || '未取到主播名' }} · {{ maskAccountId(room.advertiserId) }}
                </div>
              </div>
            </div>
            <StatusLight
              :tone="deliveryTone(room.deliveryStatus)"
              :label="room.deliveryStatusLabel || room.deliveryStatus || '—'"
              strong
            />
            <el-tag
              v-if="room.sessionCrossDay"
              type="warning"
              effect="plain"
              size="small"
              :title="room.sessionCrossDayNote || '午夜前开播后一直未下播，本场按开播时间 → 现在整段累计（含昨日）'"
            >
              本场跨天 · 已含昨日
            </el-tag>
            <el-tag
              v-if="room.staleRefresh"
              type="info"
              effect="plain"
              size="small"
              :title="
                room.retainedReason === 'not_in_rooms'
                  ? '本轮大屏返回里没有这个账户（已下播或停止投放），按你的要求保留卡片与上一轮数据'
                  : '本次刷新该账户读取失败，卡片保留上一次成功的数据'
              "
            >
              {{ room.retainedReason === 'not_in_rooms' ? '本轮未返回 · 保留上轮数据' : '本轮未更新' }}
            </el-tag>
          </header>

          <div v-if="budgetUsageOf(room) !== null" class="lb-card__gauge">
            <BudgetGauge :usage="budgetUsageOf(room)" :budget="room.dailyBudget" />
          </div>

          <div class="lb-card__session" :class="{ 'lb-card__session--estimate': room.liveStartIsEstimate }">
            <div class="lb-card__session-main">
              <span class="lb-card__label">开播</span>
              <span class="lb-card__start">{{ room.liveStartAtBeijing || '—' }}</span>
              <el-tag
                v-if="room.liveStartAtBeijing"
                size="small"
                effect="plain"
                :type="room.liveStartIsEstimate || room.liveStartBasis === 'gap_fallback_day_start' ? 'warning' : (room.liveStartBasis === 'screen_confirmed' || room.liveStartBasis === 'platform_detail' ? 'success' : (room.liveStartBasis === 'platform_modify_time' ? 'warning' : 'primary'))"
              >
                {{
                  room.liveStartIsEstimate
                    ? '推定 · 非事实'
                    : room.liveStartBasis === 'platform_detail'
                      ? '平台实际开播'
                      : room.liveStartBasis === 'screen_confirmed'
                        ? '大屏核对 · 精确到秒'
                        : room.liveStartBasis === 'platform_modify_time'
                          ? '观测缺口 · 平台时间近似'
                          : room.liveStartBasis === 'gap_fallback_day_start'
                            ? '观测缺口 · 今日 00:00 兜底'
                            : '状态变更观测 · ±1 分钟'
                }}
              </el-tag>
            </div>
            <div class="lb-card__session-sub">
              已播
              <strong>{{ durationText(room) }}</strong>
              <span v-if="room.liveStartIsEstimate" class="text-warning">（推定，按小时取整）</span>
            </div>
            <p v-if="room.liveStartIsEstimate" class="lb-card__estimate-note">
              {{ plainText(room.liveStartNote) || '本场起点为小时桶推定，不等于真实开播时间' }}
            </p>
            <template v-else>
              <p class="lb-card__start-source">{{ startSourceText(room) }}</p>
              <p v-if="calibrationText(room)" class="lb-card__calib">{{ calibrationText(room) }}</p>
            </template>
          </div>

          <dl class="lb-kpis">
            <div
              v-for="item in KPI_ITEMS"
              :key="item.key"
              class="lb-kpi"
              :class="{ 'lb-kpi--lead': item.lead }"
            >
              <dt>
                {{ item.label }}
                <span v-if="item.hint" class="lb-kpi__hint">{{ item.hint }}</span>
              </dt>
              <dd class="num">
                <QcUnavailable
                  :value="room[item.key]"
                  :reason="missingOf(room, item.key)"
                  :kind="kpiMissingKind(room, item)"
                  :format="kpiFormat(item)"
                  :zero-as-missing="item.type === 'roi' || item.type === 'percent'"
                />
                <span v-if="item.sub && !isNil(room[item.sub])" class="lb-kpi__sub">
                  / {{ formatNumber(room[item.sub]) }} 单
                </span>
              </dd>
            </div>
          </dl>

          <div
            class="lb-card__tasks"
            :class="{ 'lb-card__tasks--clickable': !isNil(room.controlTaskCount) }"
            role="button"
            :tabindex="isNil(room.controlTaskCount) ? -1 : 0"
            :title="missingOf(room, 'controlTaskCount') || '点开查看在投调控任务与素材成交明细'"
            @click="openTasks(room)"
            @keydown.enter.prevent="openTasks(room)"
          >
            <span>在投调控任务 <strong class="num">{{ formatNumber(room.controlTaskCount) }}</strong> 个</span>
            <span>调控中素材 <strong class="num">{{ formatNumber(room.boostingMaterialCount) }}</strong> 个</span>
            <span v-if="!isNil(room.controlTaskCount)" class="lb-card__tasks-more">
              查看明细 <el-icon><ArrowRight /></el-icon>
            </span>
          </div>

          <div v-if="!isNil(room.last1hCost)" class="lb-card__rolling">
            近 1 小时增量（滚动窗口，非本场）：消耗 ¥{{ formatMoney(room.last1hCost) }}
            · 净成交 ¥{{ formatMoney(room.last1hSettleAmount) }}
            <span v-if="room.last1hWindowSeconds" class="muted">（窗口 {{ Math.round(room.last1hWindowSeconds / 60) }} 分钟）</span>
          </div>

          <div class="lb-top">
            <div class="lb-top__head">
              <span class="lb-top__title">
                素材排行
                <el-tooltip placement="top" :show-after="120" :width="460">
                  <template #content>
                    <div class="lb-top__tip">{{ materialCountTip(room) }}</div>
                  </template>
                  <span class="lb-top__count">
                    共 {{ formatNumber(room.materialCount) }} 条
                    <el-icon><InfoFilled /></el-icon>
                  </span>
                </el-tooltip>
              </span>
              <el-radio-group v-model="materialSort" size="small" @change="load(true)">
                <el-radio-button label="cost">按消耗</el-radio-button>
                <el-radio-button label="roi">按 ROI</el-radio-button>
              </el-radio-group>
            </div>
            <p class="lb-top__scope">{{ materialCountSentence(room) }}</p>
            <p v-if="materialSort === 'roi'" class="lb-top__sort-note">
              没有净成交（ROI 为 0 或空）的素材排在末尾并标注「无净成交」；消耗不足 ¥1 的素材也排到末尾，不参与高 ROI 排名。
            </p>
            <div v-if="!room.topMaterials?.length" class="lb-top__empty">
              {{ missingOf(room, 'topMaterials') || '本场暂无素材消耗' }}
            </div>
            <LiveMaterialRankTable v-else :materials="room.topMaterials" :room="room" />
          </div>

          <ul v-if="missingEntries(room).length" class="lb-card__missing">
            <li v-for="item in missingEntries(room)" :key="item.key">
              <b>{{ item.label }}</b>：{{ plainText(item.reason) }}
            </li>
          </ul>
          <p v-if="room.errors?.length" class="lb-card__error">{{ room.errors.join('；') }}</p>
        </article>
        </div>
      </div>

      <p v-if="rooms.length && (board.notes?.sessionScope || board.notes?.liveStart)" class="live-board__note">
        口径：{{ board.notes?.sessionScope || board.notes?.liveStart }}
      </p>
      <p v-if="rooms.length && board.notes?.settle1h" class="live-board__note">
        {{ board.notes.settle1h }}
      </p>
      <p v-if="rooms.length && board.notes?.materialScope" class="live-board__note">
        {{ board.notes.materialScope }}
      </p>
    </div>

    <LiveControlTaskDialog
      v-model="taskDialogVisible"
      :advertiser-id="taskDialogAdvertiserId"
      :room-name="taskDialogRoomName"
      show-batch-link
      @batch-link="goBatchControl"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, InfoFilled, Refresh, VideoCamera } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'

import { fetchLiveBoard } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import BudgetGauge from '@/components/common/BudgetGauge.vue'
import QcUnavailable from '@/components/common/QcUnavailable.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import StatusLight from '@/components/common/StatusLight.vue'
import LiveControlTaskDialog from '@/components/dashboard/LiveControlTaskDialog.vue'
import LiveMaterialRankTable from '@/components/dashboard/LiveMaterialRankTable.vue'
import { useAccountStore } from '@/stores/account'
import { budgetUsageOf } from '@/utils/budgetWarning'
import { formatMoney, formatNumber, formatUtcDateTime, maskAccountId } from '@/utils/format'
import { materialCountSentence, materialCountTip } from '@/utils/liveMaterial'

const props = defineProps({
  // 与 /dashboard/live-board 的 advertiser_ids 对齐：汇总视图固定传 all
  scopeId: { type: String, default: 'all' },
  // 直播间盯盘页的选中集合：空 = 全部在播；非空 = 只展示这些直播间，并按点击顺序排列
  selectedIds: { type: Array, default: () => [] },
})
const emit = defineEmits(['board-loaded'])

const KPI_ITEMS = [
  // 首行三项作为视觉重点：本场消耗 / 净 ROI / 1 小时净成交金额
  { key: 'sessionCost', label: '本场消耗', type: 'money', hint: '账户级', lead: true },
  { key: 'sessionRoi', label: '净 ROI', type: 'roi', hint: '本场', lead: true },
  { key: 'sessionSettleAmount', label: '1 小时净成交金额', type: 'money', hint: '本场累计', lead: true },
  // 次一级指标：单均成本 / 近 5 分钟 / 成交 / 退款率等
  { key: 'sessionCompositeCost', label: '综合订单成本', type: 'money', hint: '消耗/成交单数' },
  { key: 'last5mCost', label: '近 5 分钟消耗', type: 'money' },
  { key: 'sessionGmv', label: '整体成交金额', type: 'money', hint: '本场' },
  { key: 'sessionPayOrderCount', label: '成交单数', type: 'number', hint: '本场' },
  { key: 'sessionSettleOrderCount', label: '1 小时净成交单数', type: 'number', hint: '本场累计' },
  { key: 'sessionRefundRate', label: '1 小时退款率', type: 'percent', hint: '本场' },
]

// 只展示卡片上真正出现的字段对应的缺数原因，避免把未展示字段的原因也铺出来
const MISSING_LABELS = {
  liveStartAt: '开播时间',
  liveDurationSeconds: '已播时长',
  sessionCost: '本场消耗',
  last5mCost: '近 5 分钟消耗',
  sessionCompositeCost: '综合订单成本',
  sessionRoi: '净 ROI',
  sessionGmv: '整体成交金额',
  sessionRefundRate: '1 小时退款率',
  controlTaskCount: '调控任务',
  topMaterials: '素材排行',
}

// 接口数据产生节奏：状态 60s 一次、素材累计快照 300s 一次；
// 页面按 30s 轮询，服务端有 45s 整份响应缓存，命中缓存时不会额外打千川接口。
const POLL_INTERVAL_MS = 30 * 1000

const board = ref({ rooms: [], liveCount: 0, notes: {}, generatedAt: null, skipped: [] })
const materialSort = ref('cost')
const loading = ref(false)
const errorMessage = ref('')
// 服务端明确没有可用快照：页头计数与空态都不能显示 0 / 「没有在播」
const boardUnavailable = computed(() => board.value?.hasSnapshot === false)
// 横幅标题：回退快照时写清快照时间；没有快照时明确说「暂无可用快照」，不冒充上次数据
const alertTitle = computed(() => {
  if (board.value?.hasSnapshot === false) return '暂无可用快照，请稍后重试'
  const at = board.value?.snapshotAt || board.value?.generatedAt
  return at
    ? `大屏刷新失败，展示 ${formatUtcDateTime(at)} 的上一次成功快照`
    : '大屏刷新失败，展示的是上一次成功的数据'
})
const countdown = ref(0)
// 后端返回的「本轮跳过 / 冷却」信息：有值时页面提示并顺延下一次自动刷新
const roundSkip = ref(null)
let pollTimer = null
let countdownTimer = null
let lastFetchAt = 0
// 冷却结束前不再自动发请求，避免在限流期继续打接口
let nextAllowedAt = 0
let requestSeq = 0
let inFlight = null

const allRooms = computed(() => board.value.rooms || [])

// 开播时间取状态变更口径字段 liveStartAt（无时区 UTC ISO），转毫秒用于排序；
// 取不到（未开播/口径缺失）返回 null，排序时统一放最后
const liveStartMs = (room) => {
  const raw = room?.liveStartAt
  if (!raw) return null
  const text = /[zZ]|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw}Z`
  const ms = Date.parse(text)
  return Number.isNaN(ms) ? null : ms
}

// 取数仍然只有一份 board：选择只是在渲染层过滤 + 重排，不重新请求、不另算口径
const rooms = computed(() => {
  const ids = props.selectedIds || []
  if (!ids.length) {
    // 全部展示：按开播时间正序（开播越早越靠前），取不到开播时间的放最后
    return [...allRooms.value].sort((a, b) => {
      const ta = liveStartMs(a)
      const tb = liveStartMs(b)
      if (ta === null && tb === null) return 0
      if (ta === null) return 1
      if (tb === null) return -1
      return ta - tb
    })
  }
  // 选中若干直播间：按点击顺序展示
  const byId = new Map(allRooms.value.map((room) => [room.advertiserId, room]))
  return ids.map((id) => byId.get(id)).filter(Boolean)
})
const skipped = computed(() => board.value.skipped || [])
const statusProbeText = computed(() =>
  board.value.statusProbeIntervalSeconds ? `${board.value.statusProbeIntervalSeconds}s` : '60s',
)
const sampleText = computed(() =>
  board.value.sampleIntervalSeconds ? `${Math.round(board.value.sampleIntervalSeconds / 60)} 分钟` : '5 分钟',
)
const countdownText = computed(() => `下次自动刷新 ${countdown.value}s`)

const isNil = (value) => value === null || value === undefined

// 后端提示文案里带 markdown 加粗（如「**推定**」），页面按纯文本展示
const plainText = (text) => String(text || '').replace(/\*\*/g, '')

const kpiFormat = (item) => (item.type === 'percent' ? 'percentValue' : item.type)
const kpiMissingKind = (room, item) => {
  const value = room[item.key]
  if (!isNil(value) && Number(value) === 0) return 'zero'
  return missingOf(room, item.key) ? 'failure' : 'empty'
}

// 缺数原因统一从接口的 missing 里取，前端不自己编原因
const missingOf = (room, key) => room.missing?.[key] || ''

const missingEntries = (room) =>
  Object.keys(MISSING_LABELS)
    .filter((key) => room.missing?.[key])
    .map((key) => ({ key, label: MISSING_LABELS[key], reason: room.missing[key] }))

const formatDuration = (seconds) => {
  const total = Number(seconds)
  if (!Number.isFinite(total) || total < 0) return '—'
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  return hours ? `${hours} 小时 ${minutes} 分` : `${minutes} 分`
}

const durationText = (room) => {
  const text = formatDuration(room.liveDurationSeconds)
  return room.liveStartIsEstimate && text !== '—' ? `约 ${text}` : text
}

// modify_time 只做交叉校准，写清楚它不是事实口径
const calibrationText = (room) => {
  const calibration = room.liveStartCalibration
  if (!calibration?.planModifyTime) return ''
  const delta = calibration.deltaSeconds
  const suffix = Number.isFinite(delta) ? `，比观测时间早 ${Math.abs(delta)} 秒` : ''
  return `校准：计划 modify_time ${calibration.planModifyTime}${suffix}（仅参考，不作为开播事实）`
}

// 开播时间来源与精度：大屏核对值（精确到秒）与我们的状态探测观测值分开写清楚
const startSourceText = (room) => {
  // 平台详情（today_live/room/detail）返回的实际开播时间：直接当事实口径，不再写观测说明
  if (room.liveStartBasis === 'platform_detail') {
    const platformStart = room.platformDetailStartAt || room.liveStartAtBeijing || '—'
    const diff = Number.isFinite(room.platformDetailDiffSeconds)
      ? `；比本地状态观测${room.platformDetailDiffSeconds < 0 ? '早' : '晚'} ${Math.abs(Math.round(room.platformDetailDiffSeconds))} 秒`
      : ''
    return `来源：平台实际开播 ${platformStart}（today_live/room/detail，精确到秒）${diff}`
  }
  if (room.liveStartBasis === 'screen_confirmed') {
    const delta = Number.isFinite(room.liveStartDeltaSeconds)
      ? `，比观测${room.liveStartDeltaSeconds < 0 ? '早' : '晚'} ${Math.abs(room.liveStartDeltaSeconds)} 秒`
      : ''
    return `${room.liveStartSource || '千川大屏开播时间'}；本系统状态探测首次观测 ${room.liveStartObservedAtBeijing || '—'}（±1 分钟）${delta}`
  }
  if (room.liveStartIsEstimate) return '本场起点为小时桶推定，不是真实开播时间'
  if (room.liveStartBasis === 'platform_modify_time') {
    const hours = Number.isFinite(room.sessionGapSeconds)
      ? `（本地观测缺口 ${(room.sessionGapSeconds / 3600).toFixed(1)} 小时）`
      : ''
    return `缺口期间未观测到下播/开播，改用平台计划最后修改时间近似${hours}，与真实开播可能相差几分钟`
  }
  if (room.liveStartBasis === 'gap_fallback_day_start') {
    return '缺口期间未观测到下播/开播，平台时间不可用，按今日 00:00 兜底，实际开播可能更晚'
  }
  return '本系统状态探测首次观测到投放中（间隔 60 秒，±1 分钟）'
}

// 只有后台真实素材 ID（纯数字）才展示，直播间画面/未知素材的合成 key 不冒充素材 ID
// 素材排行的统计口径由 utils/liveMaterial 统一提供，表格由 LiveMaterialRankTable 渲染
const taskDialogVisible = ref(false)
const taskDialogAdvertiserId = ref('')
const taskDialogRoomName = ref('')

const router = useRouter()
const accountStore = useAccountStore()

// 大屏是直播计划维度、批量页是店铺维度：跳转只做店铺级定位，不改数据口径；
// 店铺复用 accountStore 预选（与批量页下拉同一份状态），页签用路由参数带过去。
const goBatchControl = () => {
  const advertiserId = taskDialogAdvertiserId.value
  if (!advertiserId) return
  accountStore.setAccount(advertiserId)
  taskDialogVisible.value = false
  router.push({ name: 'batch', query: { advertiserId, tab: 'live' } })
}

// 与直播大屏卡片一致：没有在投调控任务计数（未在播/读取失败）时不打开
const openTasks = (room) => {
  if (isNil(room.controlTaskCount)) return
  taskDialogAdvertiserId.value = room.advertiserId
  taskDialogRoomName.value = room.advertiserName || room.advertiserId
  taskDialogVisible.value = true
}

// 状态灯只用三色：正常 / 需要关注 / 需要立刻处理；其余状态一律灰灯，不引入第四种颜色
const deliveryTone = (status) =>
  status === 'DELIVERY_OK'
    ? 'ok'
    : status === 'ADVERTISER_OFFLINE_BUDGET'
      ? 'crit'
      : status === 'LIVE_ROOM_OFF'
        ? 'warn'
        : 'off'

// 本轮返回是否属于「读取失败」：有账户报错、又没有可用房间时，不能把它当成「都下播了」
const hasReadFailure = (data) =>
  (data?.skipped || []).some((item) => item.reasonKind === 'error' || item.reasonKind === 'limit')

/**
 * 增量更新大屏数据：按直播间（advertiserId）合并，保留原对象引用，
 * 让 Vue 就地打补丁而不是销毁重建卡片；数字变化只替换变化的字段。
 * 顺序也沿用上一轮，避免卡片位置跳动、滚动位置重置。
 * 本轮读取失败（限频/超时）的直播间保留上一轮卡片并标「本轮未更新」；
 * 不在本轮返回里的直播间也不删卡片（已下播 / 停止投放 / 预算耗尽被旧版本收窄），
 * 只标「本轮未返回 · 保留上轮数据」——大屏是运营盯盘用的，卡片刻意消失比数据略旧更糟。
 */
const applyBoard = (data) => {
  const prev = board.value || {}
  const prevRooms = Array.isArray(prev.rooms) ? prev.rooms : []
  const incoming = Array.isArray(data?.rooms) ? data.rooms : []
  const incomingById = new Map(incoming.map((room) => [String(room.advertiserId), room]))
  const failedIds = new Set(
    (data?.skipped || [])
      .filter((item) => item.reasonKind === 'error' || item.reasonKind === 'limit')
      .map((item) => String(item.advertiserId)),
  )
  const merged = []
  for (const old of prevRooms) {
    const id = String(old.advertiserId)
    const fresh = incomingById.get(id)
    if (fresh) {
      // 就地更新：保持对象引用不变，卡片 DOM 不重建，滚动位置也不丢
      old.staleRefresh = false
      old.retainedReason = ''
      Object.assign(old, fresh)
      merged.push(old)
      incomingById.delete(id)
    } else if (failedIds.has(id)) {
      old.staleRefresh = true
      old.retainedReason = 'refresh_failed'
      merged.push(old)
    } else {
      old.staleRefresh = true
      old.retainedReason = 'not_in_rooms'
      merged.push(old)
    }
  }
  // 新开播的直播间追加到末尾，不打断已有卡片
  for (const room of incomingById.values()) merged.push(room)
  board.value = {
    ...prev,
    ...data,
    rooms: merged,
    skipped: data?.skipped ?? prev.skipped ?? [],
  }
}

// 手动刷新成功后的明确结果：多少直播间已更新、画面是否有账户取不到（—/无数据）
const notifyRefresh = (data) => {
  if (data?.hasSnapshot === false) {
    ElMessage.warning(data?.notes?.reason || '暂无可用快照，请稍后重试')
    return
  }
  const roomList = board.value.rooms || []
  const skippedCount = (data?.skipped || []).filter(
    (item) => item.reasonKind === 'error' || item.reasonKind === 'limit',
  ).length
  const screenDown = roomList.filter((room) => room.screenStatus?.available === false).length
  const parts = [`已刷新 ${roomList.length} 个直播间`]
  if (data?.stale) {
    ElMessage.warning(`${parts.join(' · ')}；本次回源失败，展示上一次成功快照`)
    return
  }
  if (skippedCount) parts.push(`${skippedCount} 个账户读取失败`)
  if (screenDown) parts.push(`直播间画面 ${screenDown} 个账户暂无数据（—）`)
  if (skippedCount || screenDown) ElMessage.warning(parts.join(' · '))
  else ElMessage.success(parts.join(' · '))
}

// 后端本轮跳过 / 冷却信息（字段上线前恒为 null，不影响原有刷新）：
// 只在后端明确给出「跳过」标记、原因或冷却秒数时才生效，绝不按猜测的字段名误判。
const readRoundSkip = (data) => {
  if (!data || typeof data !== 'object') return null
  const flag =
    data.roundSkipped ??
    data.pollSkipped ??
    data.refreshSkipped ??
    data.skippedThisRound ??
    data.skippedRound ??
    // skipped 正常是「账户级跳过」数组，只有布尔值才代表本轮整体跳过
    (typeof data.skipped === 'boolean' ? data.skipped : undefined)
  const cooldown = data.cooldown ?? data.roundCooldown
  const rawSeconds =
    data.retryAfterSeconds ??
    data.cooldownSeconds ??
    (typeof cooldown === 'number' ? cooldown : cooldown?.remainingSeconds)
  const seconds = Number(rawSeconds)
  const reason = String(
    data.skipReason ||
      data.roundSkipReason ||
      data.pollSkipReason ||
      (cooldown && typeof cooldown === 'object' ? cooldown.reason : '') ||
      '',
  ).trim()
  // flag 明确为 false 时不把原因 / 秒数当成跳过
  if (flag === false) return null
  if (flag !== true && !reason && !(Number.isFinite(seconds) && seconds > 0)) return null
  return {
    seconds: Number.isFinite(seconds) && seconds > 0 ? Math.round(seconds) : 0,
    reason,
  }
}

const load = async (manual = false) => {
  if (inFlight) {
    // 自动轮询在途时直接复用在途请求；手动刷新不能被它吞掉，
    // 等这一轮结束后再强制回源一次，保证点「刷新」一定有新结果。
    if (!manual) return inFlight
    try {
      await inFlight
    } catch {
      /* 上一轮失败已由它自己提示，这里继续发强制刷新 */
    }
  }
  inFlight = (async () => {
    const seq = ++requestSeq
    loading.value = true
    try {
      const data = await fetchLiveBoard(
        {
          advertiser_ids: props.scopeId,
          material_sort: materialSort.value,
          material_limit: 20,
          // 手动刷新跳过后端 45 秒整份响应缓存，否则点刷新看到的是上一轮缓存
          ...(manual ? { refresh: true } : {}),
        },
        { silent: true },
      )
      if (seq !== requestSeq) return
      // 后端明确「本轮跳过 / 冷却中」：按它给的等待时间顺延，不继续打接口
      const skip = readRoundSkip(data)
      roundSkip.value = skip
      if (skip) {
        const waitSeconds = skip.seconds > 0 ? skip.seconds : Math.round(POLL_INTERVAL_MS / 1000)
        nextAllowedAt = Date.now() + waitSeconds * 1000
      } else {
        nextAllowedAt = 0
      }
      // 后端明确「没有成功快照」时不能把上一轮的 0 当成数据展示，直接置空由页面提示
      if (data?.hasSnapshot === false) {
        board.value = {
          ...data,
          rooms: [],
          skipped: data?.skipped || [],
          hasSnapshot: false,
        }
        errorMessage.value = data?.notes?.reason || '暂无可用快照，请稍后重试'
        emit('board-loaded', board.value)
        if (manual) notifyRefresh(data)
        return
      }
      applyBoard(data)
      lastFetchAt = Date.now()
      if (data?.stale) {
        // 回退快照：横幅写清快照时间，明细入口仍可用（快照里的未知条数照常显示）
        errorMessage.value =
          [data?.staleDetail, data?.notes?.stale].filter(Boolean).join('；') ||
          '本次刷新失败，已回退上一次成功快照'
      } else {
        errorMessage.value = hasReadFailure(data) && !(data?.rooms || []).length
          ? '本次刷新有账户读取失败，已保留上一次成功的数据'
          : ''
      }
      // 页面顶部的选择器 / 四个统计与卡片共用这一份 board，不另取数
      emit('board-loaded', board.value)
      if (manual) notifyRefresh(data)
    } catch (error) {
      if (seq !== requestSeq) return
      // 客户端超时/断网：有上次数据就保留；没有就明确提示「暂无可用快照」，不显示 0
      const hasPrevious = Boolean(board.value?.generatedAt) && (board.value?.rooms || []).length > 0
      if (!hasPrevious) {
        board.value = {
          ...(board.value || {}),
          rooms: [],
          skipped: [],
          generatedAt: null,
          hasSnapshot: false,
          stale: true,
        }
        errorMessage.value = `暂无可用快照，请稍后重试（${describeApiError(error)}）`
        emit('board-loaded', board.value)
        if (manual) ElMessage.error(errorMessage.value)
        return
      }
      errorMessage.value = describeApiError(error)
      if (manual) ElMessage.error(`刷新失败：${errorMessage.value}`)
    } finally {
      if (seq === requestSeq) loading.value = false
    }
    if (manual) refreshCountdown()
  })()
  try {
    await inFlight
  } finally {
    inFlight = null
  }
}

// 下次自动刷新的时刻：常规按轮询周期，后端要求冷却时以冷却结束时间为准
const nextPollAt = () =>
  Math.max(lastFetchAt ? lastFetchAt + POLL_INTERVAL_MS : 0, nextAllowedAt || 0)

const refreshCountdown = () => {
  const target = nextPollAt()
  if (!target) {
    countdown.value = Math.round(POLL_INTERVAL_MS / 1000)
    return
  }
  countdown.value = Math.max(0, Math.round((target - Date.now()) / 1000))
}

// 页面不可见（切标签页 / 最小化）时暂停轮询：后台不再持续占用千川接口配额；
// 回到前台若已超过一个轮询周期，立即补一次，避免看到过期数据。
const onVisibilityChange = () => {
  if (document.hidden) return
  refreshCountdown()
  if (Date.now() < nextAllowedAt) return
  if (!lastFetchAt || Date.now() - lastFetchAt >= POLL_INTERVAL_MS) load()
}

onMounted(() => {
  load()
  refreshCountdown()
  pollTimer = setInterval(() => {
    // 页面在后台不轮询；上一轮未返回时 load() 会复用在途请求，不会叠加
    if (document.hidden) return
    if (Date.now() < nextAllowedAt) return
    load()
  }, POLL_INTERVAL_MS)
  countdownTimer = setInterval(refreshCountdown, 1000)
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange)
  clearInterval(pollTimer)
  clearInterval(countdownTimer)
  requestSeq += 1
})
</script>

<style scoped>
.live-board {
  margin-bottom: 16px;
}

/* 大屏容器：与其他板块同一张纸面，靠细线与卡片边界区分；不再是深蓝底 */
.live-board.panel {
  background: var(--qc-card);
  border-color: var(--qc-line);
  box-shadow: var(--qc-shadow);
}

.live-board__head {
  flex-wrap: wrap;
  border-bottom-color: var(--qc-line);
}

.live-board__head .panel__title {
  color: var(--qc-ink);
}

.live-board__head .tag-soft {
  background: var(--qc-card);
  color: var(--qc-ink-2);
}

.live-board__actions :deep(.el-button) {
  color: var(--qc-ink-2);
  background: var(--qc-card);
  border-color: var(--qc-line-strong);
}

.live-board__actions :deep(.el-button.is-text) {
  background: transparent;
  border-color: transparent;
}

.live-board__actions :deep(.el-button:hover) {
  color: var(--qc-ink);
  background: var(--qc-inset);
  border-color: var(--qc-ink-3);
}

.live-board__title {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.live-board__meta {
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.live-board__filter-note {
  font-size: 11px;
  color: var(--qc-ink-2);
  background: var(--qc-inset);
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  padding: 1px 7px;
}

.live-board__actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.live-board__countdown {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
}

.live-board__skip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 7px;
  border: 1px solid rgba(162, 98, 0, 0.35);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-warning-soft);
  color: var(--qc-warning);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 19px;
  white-space: nowrap;
}

.live-board__skip-help {
  font-size: 12px;
  cursor: help;
}

.live-board__alert {
  margin: 0 16px 12px;
}

.live-board__loading {
  min-height: 160px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--qc-ink-3);
  font-size: 13px;
}

.live-board__empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 28px 16px;
  text-align: center;
}

.live-board__empty-icon {
  font-size: 26px;
  color: var(--qc-ink-3);
}

.live-board__empty-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--qc-ink);
}

.live-board__empty-desc {
  margin: 0;
  max-width: 620px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.live-board__skipped {
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
  font-size: 12px;
  color: var(--qc-warning);
}

/* 白框区域一行 2 个直播间（2-2-1）；超过 2 个才在框内纵向滚动 */
.live-board__scroll {
  min-width: 0;
}

.live-board__scroll--limited {
  max-height: calc(100vh - 210px);
  overflow-y: auto;
  padding-right: 4px;
}

.live-board__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  align-items: start;
}

.live-board__note {
  margin: 14px 0 0;
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.lb-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  padding: 14px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: #fff;
}

/* 预算耗尽：卡片保留但整卡加红色描边，与「投放中（绿）/已暂停（灰）」一眼区分 */
.lb-card--budget {
  border-color: rgba(179, 38, 30, 0.45);
  border-left-width: 3px;
  background: var(--qc-danger-soft);
}

.lb-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

/* 日预算刻度条：卡内最靠近「要不要动手」的一行，用细线与其他信息分开 */
.lb-card__gauge {
  margin-top: -6px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--qc-line);
}

.lb-card__ident {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.lb-card__ident-text {
  min-width: 0;
}

.lb-card__name {
  font-size: 14.5px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.lb-card__sub {
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.lb-card__session {
  padding: 9px 11px;
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
  border: 1px solid var(--qc-line);
}

.lb-card__session--estimate {
  background: var(--qc-warning-soft);
  border-color: rgba(162, 98, 0, 0.35);
}

.lb-card__session-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.lb-card__label {
  font-size: 12px;
  color: var(--qc-ink-3);
}

.lb-card__start {
  font-size: 15px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.lb-card__session--estimate .lb-card__start {
  border-bottom: 1px dashed var(--qc-warning);
}

.lb-card__session-sub {
  margin-top: 4px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.lb-card__estimate-note {
  margin: 6px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-warning);
}

.lb-card__calib {
  margin: 6px 0 0;
  font-size: 11px;
  color: var(--qc-ink-3);
}

.lb-kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px 12px;
  margin: 0;
}

.lb-kpi dt {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  margin-bottom: 2px;
}

.lb-kpi dd {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.35;
}

/* 首行三项：字号与字重提升，窄卡三等分不换行 */
.lb-kpi--lead {
  min-width: 0;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--qc-line);
}

.lb-kpi--lead dt {
  font-size: 12px;
  font-weight: 600;
  color: var(--qc-ink-2);
  margin-bottom: 4px;
  white-space: nowrap;
}

.lb-kpi--lead dd {
  font-size: 20px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.02em;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.lb-kpi__hint {
  margin-left: 3px;
  font-size: 10.5px;
  color: var(--qc-ink-3);
}

.lb-kpi__sub {
  font-size: 11px;
  font-weight: 400;
  color: var(--qc-ink-3);
}

.lb-card__tasks {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  padding: 7px 10px;
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
  font-size: 11.5px;
  color: var(--qc-ink-2);
  border: 1px solid var(--qc-line);
}

.lb-card__tasks--clickable {
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.lb-card__tasks--clickable:hover,
.lb-card__tasks--clickable:focus-visible {
  background: var(--qc-card);
  border-color: var(--qc-ink-3);
  outline: none;
}

.lb-card__tasks-more {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  margin-left: auto;
  font-size: 11.5px;
  color: var(--qc-primary);
}

.lb-card__rolling {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
}

.lb-top__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  font-weight: 500;
  color: var(--qc-ink-2);
  margin-bottom: 4px;
}

.lb-top__title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.lb-top__count {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  font-size: 11.5px;
  font-weight: 400;
  color: var(--qc-ink-3);
  cursor: help;
  border-bottom: 1px dashed var(--qc-line);
}

.lb-top__tip {
  white-space: pre-line;
  font-size: 12px;
  line-height: 1.7;
}

.lb-top__scope {
  margin: 0 0 6px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}

.lb-top__sort-note {
  margin: 0 0 6px;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}

.lb-top__empty {
  padding: 8px 0;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.lb-top__scroll {
  max-height: 320px;
  overflow-y: auto;
}

.lb-top__table {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
  font-size: 10.5px;
}

/* 列宽走 colgroup 百分比：素材名固定占第一列（长名只在本列省略），
   其余 6 列统一 11% 等分——单直播间与多直播间共用同一比例，不写死像素。 */
.lb-top__col-name {
  width: 34%;
}

.lb-top__col-kind,
.lb-top__col-cost,
.lb-top__col-roi,
.lb-top__col-order,
.lb-top__col-gmv,
.lb-top__col-boost {
  width: 11%;
}

.lb-top__table th {
  padding: 4px;
  text-align: left;
  font-weight: 500;
  color: var(--qc-ink-3);
  border-bottom: 1px solid var(--qc-line);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 11px;
}

.lb-top__table th.num,
.lb-top__table td.num {
  text-align: right;
}

.lb-top__table td {
  padding: 5px 4px;
  border-bottom: 1px dashed var(--qc-line);
  vertical-align: middle;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.lb-top__table tr:last-child td {
  border-bottom: none;
}

.lb-top__table td:nth-child(3),
.lb-top__table td:nth-child(4),
.lb-top__table td:nth-child(5),
.lb-top__table td:nth-child(6),
.lb-top__table td:nth-child(7) {
  text-align: right;
}

/* 来源列（第 2 列）：表头与数据一起居中，避免文字紧贴素材列、右侧留白过多 */
.lb-top__table th:nth-child(2),
.lb-top__table td:nth-child(2) {
  text-align: center;
}

.lb-top__table td.lb-top__kind {
  font-size: 9.5px;
  color: var(--qc-ink-3);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.lb-top__flag {
  display: inline-block;
  margin-left: 2px;
  padding: 0 2px;
  font-size: 9px;
  line-height: 13px;
  color: var(--qc-ink-3);
  border: 1px solid var(--qc-line);
  border-radius: 3px;
}

/* 列宽只有 34px：不用 el-tag（自带 padding 会溢出），用紧凑文字保证一眼可见 */
.lb-top__zero {
  font-size: 10px;
  color: var(--qc-danger);
}

.lb-top__boost {
  font-size: 9.5px;
  color: var(--qc-ink-3);
}

.lb-top__boost.is-PROCESSING {
  color: var(--qc-warning);
}

.lb-top__boost.is-FROZEN {
  color: var(--qc-primary);
}

/* 未加入投放 / 不可投：灰色底 + 删除线不适用，用低饱和告警色，避免被当成可点按钮 */
.lb-top__boost.is-blocked {
  display: inline-block;
  padding: 1px 4px;
  border-radius: 4px;
  border: 1px solid rgba(180, 83, 9, 0.35);
  background: rgba(180, 83, 9, 0.08);
  color: #b45309;
  font-weight: 600;
  white-space: nowrap;
}

.lb-top__lock {
  display: inline-block;
  margin-left: 4px;
  padding: 0 4px;
  border-radius: 3px;
  background: rgba(180, 83, 9, 0.1);
  color: #b45309;
  font-size: 9.5px;
  line-height: 14px;
  font-weight: 600;
  vertical-align: 1px;
  white-space: nowrap;
}

.lb-top__name {
  overflow: hidden;
}

.lb-top__mate {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.lb-top__mate-text {
  min-width: 0;
  flex: 1;
}

.lb-top__name-text {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.lb-top__mid {
  margin-top: 1px;
  font-size: 9.5px;
  line-height: 1.4;
  letter-spacing: -0.35px;
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.lb-card__start-source {
  margin: 2px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}

.lb-card__missing {
  margin: 0;
  padding: 8px 10px;
  list-style: none;
  border-radius: 8px;
  background: #f9fafb;
  font-size: 11px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.lb-card__missing b {
  font-weight: 500;
  color: var(--qc-ink-2);
}

.lb-card__error {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-danger);
}

@media (max-width: 980px) {
  .live-board__grid {
    grid-template-columns: 1fr;
  }

  .live-board__scroll--limited {
    max-height: none;
    overflow-y: visible;
  }
}
</style>

<style>
/* popover 内容会 teleport 到 body，scoped 样式不生效 */
.lb-caliber__title {
  margin: 0 0 4px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--qc-ink-1);
}

.lb-caliber__title:not(:first-child) {
  margin-top: 10px;
}

.lb-caliber__premise {
  margin: 0 0 4px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.lb-caliber__list {
  margin: 0;
  padding-left: 16px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--qc-ink-2);
}

.lb-caliber__list li {
  margin-bottom: 3px;
}

/* 调控任务弹窗已改为共享 ControlTaskInlineTable，原弹窗样式随旧实现一并移除 */
</style>
