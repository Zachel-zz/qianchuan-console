<template>
  <section class="live-board panel">
    <div class="panel__head live-board__head">
      <div class="live-board__title">
        <h2 class="panel__title">直播间实时大屏</h2>
        <span class="tag-soft">
          <QcUnavailable
            v-if="boardUnavailable"
            :value="null"
            :reason="unavailableReason"
            kind="snapshot"
          />
          <template v-else>{{ rooms.length }} 个直播间</template>
        </span>
        <span v-if="selectedIds.length" class="live-board__filter-note">
          已选 {{ rooms.length }}/{{ allRooms.length }}
        </span>
        <!-- 顶部只留「最近更新」；每张卡的更新时间写在卡片内，不再有整屏「下次自动刷新 30s」 -->
        <span class="live-board__meta">
          <span v-if="mode === 'legacy'" class="live-board__legacy" :title="legacyReason">
            已回退整屏刷新 ·
          </span>
          <template v-else>按账户独立刷新 · </template>
          状态探测 {{ statusProbeText }} · 素材快照 {{ sampleText }}
          <template v-if="globalUpdatedAt"> · 最近更新 {{ clockText(globalUpdatedAt) }}</template>
        </span>
      </div>
      <div class="live-board__actions">
        <span
          v-if="roundSkip && mode === 'legacy'"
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
        <span v-if="mode === 'legacy'" class="live-board__countdown">{{ countdownText }}</span>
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
        <el-button size="small" :icon="Refresh" :loading="refreshingAny" @click="manualRefreshAll">刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="globalError"
      class="live-board__alert"
      type="warning"
      :closable="false"
      show-icon
      :title="alertTitle"
      :description="globalError"
    />

    <div class="panel__body">
      <!-- 首屏账户列表还没回来：先给骨架卡，不做整屏 loading，也不冒充「没有直播间」 -->
      <div v-if="!cards.length && !accountsState.loaded" class="live-board__grid">
        <article v-for="n in 2" :key="n" class="lb-card lb-card--pending">
          <div class="lb-skeleton__bar lb-skeleton__bar--title" />
          <div class="lb-skeleton__bar" />
          <div class="lb-skeleton__bar lb-skeleton__bar--short" />
          <div class="lb-skeleton__bar" />
          <p class="lb-card__skeleton-text">正在读取在播账户…</p>
        </article>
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
          :class="{
            'lb-card--budget': room.budgetExhausted,
            'lb-card--ended': room._endedAt,
            'lb-card--stale': room._stale && !room._endedAt,
            'lb-card--pending': !room._hasData,
          }"
        >
          <header class="lb-card__head">
            <div class="lb-card__ident">
              <RoomAvatar
                :src="room.awemeAvatar || room.roomAvatar"
                :name="room.roomTitle || room.anchorName || room.awemeName || room.advertiserName"
              />
              <div class="lb-card__ident-text">
                <div class="lb-card__name">{{ room.advertiserName || '未知账户' }}</div>
                <div class="lb-card__sub">
                  {{ room.anchorName || room.awemeName || '未取到主播名' }} ·
                  {{ maskAccountId(room.advertiserId) }}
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
              v-if="room._endedAt"
              type="info"
              effect="plain"
              size="small"
              title="账户已不在在播列表：卡片保留 2 分钟灰态后再移出，避免突然消失"
            >
              已下播
            </el-tag>
          </header>

          <!-- 每张卡自己的更新时间 / 过期 / 冷却：某张卡慢或失败只影响这张卡，不整屏 loading -->
          <div class="lb-card__freshness">
            <span v-if="room._updatedAt" class="lb-card__updated">
              更新于 {{ clockText(room._updatedAt) }}
            </span>
            <span v-else class="lb-card__updated lb-card__updated--pending">尚未更新</span>
            <el-tag
              v-if="room._stale && !room._endedAt"
              type="warning"
              effect="plain"
              size="small"
              :title="staleTitle(room)"
            >
              数据可能过期
            </el-tag>
            <el-tag
              v-if="cooldownText(room)"
              type="info"
              effect="plain"
              size="small"
              :title="room._cooldownReason || '后端本轮跳过该账户，稍后自动重试'"
            >
              {{ cooldownText(room) }}
            </el-tag>
            <span v-if="room._inFlight" class="lb-card__refreshing">刷新中…</span>
          </div>

          <template v-if="!room._hasData">
            <!-- 已下播：不再空转，也不用骨架暗示「在加载」 -->
            <div v-if="room._endedAt" class="lb-card__state" data-testid="live-board-card-ended">
              <p class="lb-card__state-title">已下播</p>
              <p class="lb-card__state-desc">该账户已不在直播，本卡停止自动刷新。</p>
            </div>
            <!-- 首轮失败 / 超时 / 后端回 room=null：给错误态 + 重试，不留无限骨架 -->
            <div
              v-else-if="room._error"
              class="lb-card__state lb-card__state--error"
              data-testid="live-board-card-error"
            >
              <p class="lb-card__state-title">数据加载失败</p>
              <p class="lb-card__state-desc">{{ room._error }}</p>
              <el-button
                size="small"
                :loading="room._inFlight"
                data-testid="live-board-card-retry"
                @click.stop="retryCard(room)"
              >
                重试
              </el-button>
            </div>
            <template v-else>
              <div class="lb-card__skeleton">
                <div class="lb-skeleton__bar" />
                <div class="lb-skeleton__bar lb-skeleton__bar--short" />
                <div class="lb-skeleton__bar" />
              </div>
              <p class="lb-card__skeleton-text">
                等待首次刷新（按该账户开播秒数错峰，之后每 60 秒一次）…
              </p>
            </template>
          </template>
          <template v-else>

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
            <span>在投调控任务 <strong class="num">{{ formatNumber(pendingTaskCountOf(room)) }}</strong> 个</span>
            <span>调控中素材 <strong class="num">{{ formatNumber(pendingMaterialCountOf(room)) }}</strong> 个</span>
            <span
              v-if="endedNoteOf(room)"
              class="lb-card__tasks-ended"
              :title="'本页刚结束的任务仍在平台处理，计数已按结束扣减；后端快照跟上后自动恢复'"
            >
              {{ endedNoteOf(room) }}
            </span>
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
              <el-radio-group v-model="materialSort" size="small" @change="manualRefreshAll">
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
          </template>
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
      @changed="onTaskChanged"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, InfoFilled, Refresh, VideoCamera } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'

import { fetchLiveBoard, fetchLiveBoardAccounts, fetchLiveBoardRoom } from '@/api/modules/ops'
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

// 刷新节奏：每张卡各自 60 秒；账户列表 60 秒；手动刷新每张间隔约 1 秒错峰
const CARD_INTERVAL_MS = 60 * 1000
const ACCOUNTS_INTERVAL_MS = 60 * 1000
const MANUAL_STAGGER_MS = 1000
const RESUME_STAGGER_MS = 400
// 单卡请求上限：后端单账户构建最长 25 秒，前端 10 秒就给出错误态 + 重试，不留无限骨架
const CARD_TIMEOUT_MS = 10 * 1000
// 回退整屏模式仍按 30 秒轮询：服务端有 45 秒整份缓存，命中缓存不额外打千川接口
const LEGACY_POLL_MS = 30 * 1000

// 刷新模式：per-account = 按账户独立刷新；legacy = 新接口未就绪时回退旧整屏接口
const mode = ref('per-account')
const legacyReason = ref('')
// 仅回退整屏模式使用：保留旧 board 结构给顶部/空态/口径文案
const board = ref({ rooms: [], liveCount: 0, notes: {}, generatedAt: null, skipped: [] })
// 每账户一张卡：卡片对象本身也是 room 数据载体（就地合并，DOM 不重建）
const cards = ref([])
const accountsState = ref({ loaded: false, error: '', refreshedAt: null, stale: false })
const materialSort = ref('cost')
const loading = ref(false)
const errorMessage = ref('')
const countdown = ref(0)
// 回退整屏模式的后端「本轮跳过 / 冷却」信息（按账户模式下冷却落在每张卡上）
const roundSkip = ref(null)
let tickTimer = null
let accountsNextAt = 0
let accountsInFlight = null
let legacyNextAt = 0
let legacyInFlight = null
let lastFetchAt = 0
// 冷却结束前不再自动发请求，避免在限流期继续打接口（仅回退整屏模式）
let nextAllowedAt = 0
let requestSeq = 0
let manualPending = 0
let manualOk = 0
let manualFailed = 0

// 开播时间的秒数：13:35:32 → 32，把该账户的 60 秒刷新对齐到每分钟 :32
const startSecondOf = (startAt, advertiserId) => {
  const match = String(startAt || '').match(/\d{1,2}:\d{2}:(\d{2})/)
  if (match) return Number(match[1])
  // 没有开播时间（未开播 / 字段缺失）时按账户号散列，避免所有卡挤在同一秒发请求
  const text = String(advertiserId || '')
  let hash = 0
  for (let i = 0; i < text.length; i += 1) hash = (hash * 31 + text.charCodeAt(i)) % 60
  return hash
}

// 下一次落在「每分钟第 phase 秒」的时刻（严格晚于 now），也就是该账户的首刷延迟
const nextPhaseAt = (phase, now = Date.now()) => {
  const second = (((Number(phase) || 0) % 60) + 60) % 60
  const date = new Date(now)
  date.setMilliseconds(0)
  date.setSeconds(second)
  let target = date.getTime()
  if (target <= now) target += CARD_INTERVAL_MS
  return target
}

// 后端时间字段（UTC ISO）转毫秒；解析不出来返回 0
const parseTime = (value) => {
  if (!value) return 0
  const text = String(value)
  const ms = Date.parse(/[zZ]|[+-]\d{2}:?\d{2}$/.test(text) ? text : `${text}Z`)
  return Number.isNaN(ms) ? 0 : ms
}

// 只采信落在合理窗口内的 nextRefreshAt，避免时区不一致把下次刷新推到几小时后
const nextRunFromServer = (value, phase) => {
  const ms = parseTime(value)
  const now = Date.now()
  if (ms && ms > now + 1000 && ms <= now + 90 * 1000) return ms
  return nextPhaseAt(phase, now)
}

// 新接口未上线（404/405/501）或超时：回退旧整屏接口，保证灰度期间页面可用
const isFallbackError = (error) => {
  const status = error?.response?.status
  if (status === 404 || status === 405 || status === 501) return true
  return error?.code === 'ECONNABORTED' || error?.code === 'ETIMEDOUT'
}

// 单卡冷却：兼容 { remainingSeconds, reason } / 纯数字 / cooldownSeconds 三种形态
const readCooldown = (data) => {
  const raw = data?.cooldown
  const seconds = Number(
    typeof raw === 'number'
      ? raw
      : raw?.remainingSeconds ?? raw?.seconds ?? data?.cooldownSeconds ?? data?.retryAfterSeconds,
  )
  const reason = String(
    (typeof raw === 'object' ? raw?.reason : '') || data?.cooldownReason || data?.skipReason || '',
  ).trim()
  if (!Number.isFinite(seconds) || seconds <= 0) return null
  return { seconds: Math.round(seconds), reason }
}

// 本地时间 HH:mm:ss：卡片只写「更新于」，不再出现整屏「数据截止」
const clockText = (ms) => (ms ? new Date(ms).toLocaleTimeString('zh-CN', { hour12: false }) : '—')

const cooldownText = (card) =>
  card._cooldownSeconds ? `本轮跳过，稍后重试（约 ${card._cooldownSeconds}s）` : ''

const staleTitle = (card) => {
  const at = card._updatedAt ? clockText(card._updatedAt) : '未知时间'
  const reason = card._error || card._cooldownReason || '本次刷新未返回该账户'
  return `${reason}；卡片保留 ${at} 的数据，其余卡不受影响`
}

const latestUpdatedAt = () =>
  cards.value.reduce((max, card) => Math.max(max, card._updatedAt || 0), 0)

// 建卡：账户列表字段先顶上，等该卡自己的单卡接口返回后再就地合并 room 数据
const createCard = (account) => {
  const phase = startSecondOf(account?.startAt, account?.advertiserId)
  return {
    advertiserId: String(account?.advertiserId || ''),
    advertiserName: account?.advertiserName || '',
    awemeId: account?.awemeId || '',
    awemeName: account?.awemeName || '',
    awemeAvatar: account?.awemeAvatar || '',
    startAt: account?.startAt || '',
    accountStatus: account?.status || '',
    // 下划线字段是本卡的本地状态，不会与后端 room 字段重名
    _phase: phase,
    _hasData: false,
    _updatedAt: 0,
    _error: '',
    _stale: false,
    _cooldownUntil: 0,
    _cooldownSeconds: 0,
    _cooldownReason: '',
    _endedAt: 0,
    _inFlight: false,
    _nextRunAt: nextPhaseAt(phase),
    _manual: false,
  }
}

const globalUpdatedAt = computed(() => latestUpdatedAt())
const allRooms = computed(() => cards.value)

// 服务端明确没有可用快照：页头计数与空态都不能显示 0 / 「没有在播」
const boardUnavailable = computed(() => {
  if (mode.value === 'legacy') return board.value?.hasSnapshot === false
  const anyData = cards.value.some((card) => card._hasData)
  if (anyData) return false
  return Boolean(accountsState.value.error) || cards.value.some((card) => card._error)
})
// 缺数原因：按账户模式下把失败账户的原因汇总成一句，不再冒充「直播间全空」
const unavailableReason = computed(() => {
  if (mode.value === 'legacy') {
    return board.value.notes?.reason || '本次取数超时或失败，且该账户范围还没有成功过的数据'
  }
  const failed = cards.value.filter((card) => card._error)
  if (failed.length) return `${failed.length} 个账户取数失败：${failed[0]._error}`
  return accountsState.value.error || '本次取数超时或失败，且该账户范围还没有成功过的数据'
})
// 横幅标题：回退整屏模式沿用旧文案；按账户模式只报账户列表失败
const alertTitle = computed(() => {
  if (mode.value !== 'legacy') return '在播账户列表读取失败，已保留上一次数据'
  if (board.value?.hasSnapshot === false) return '暂无可用快照，请稍后重试'
  const at = board.value?.snapshotAt || board.value?.generatedAt
  return at
    ? `大屏刷新失败，展示 ${formatUtcDateTime(at)} 的上一次成功快照`
    : '大屏刷新失败，展示的是上一次成功的数据'
})
// 顶部横幅只报账户列表级失败；单卡失败写在卡片内，不整屏报警
const globalError = computed(() => {
  if (mode.value === 'legacy') return errorMessage.value
  if (!accountsState.value.error) return ''
  return cards.value.length
    ? `在播账户列表读取失败：${accountsState.value.error}（卡片保留上一轮数据，下一分钟重试）`
    : `在播账户列表读取失败：${accountsState.value.error}`
})
const refreshingAny = computed(
  () => loading.value || cards.value.some((card) => card._inFlight),
)

// 开播时间取状态变更口径字段 liveStartAt（无时区 UTC ISO），转毫秒用于排序；
// 开播时间取状态变更口径字段 liveStartAt（无时区 UTC ISO），转毫秒用于排序；
// 取不到（未开播/口径缺失）返回 null，排序时统一放最后
const liveStartMs = (room) => {
  const raw = room?.liveStartAt
  if (!raw) return null
  const text = /[zZ]|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : `${raw}Z`
  const ms = Date.parse(text)
  return Number.isNaN(ms) ? null : ms
}

// 单卡还没返回数据时用账户列表的 startAt 兜底，取不到则放最后
const cardStartMs = (card) => {
  const fromRoom = liveStartMs(card)
  return fromRoom === null ? parseTime(card?.startAt) || null : fromRoom
}

// 选择只是在渲染层过滤 + 重排，不重新请求、不另算口径
const rooms = computed(() => {
  const ids = props.selectedIds || []
  if (!ids.length) {
    // 全部展示：按开播时间正序（开播越早越靠前），取不到开播时间的放最后
    return [...allRooms.value].sort((a, b) => {
      const ta = cardStartMs(a)
      const tb = cardStartMs(b)
      if (ta === null && tb === null) return 0
      if (ta === null) return 1
      if (tb === null) return -1
      return ta - tb
    })
  }
  // 选中若干直播间：按点击顺序展示
  const byId = new Map(allRooms.value.map((room) => [String(room.advertiserId), room]))
  return ids.map((id) => byId.get(String(id))).filter(Boolean)
})
// 空态下列出取不到数据的账户：按账户独立刷新后，失败只落在对应卡片
const skipped = computed(() => {
  if (mode.value === 'legacy') return board.value.skipped || []
  return cards.value
    .filter((card) => card._error && !card._endedAt)
    .map((card) => ({
      advertiserId: card.advertiserId,
      advertiserName: card.advertiserName,
      reason: card._error,
      reasonKind: 'error',
    }))
})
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

// 卡片计数来自 rooms[] 快照（后端 45/60 秒缓存），面板里结束任务后必须自己先扣减：
// 已结束但平台仍在处理的任务不能继续算作「在调」，等后端快照跟上再清掉本地标记
const TASK_END_ACTIONS = new Set(['DISABLE', 'DELETE', 'PAUSE'])
const endedTaskCountOf = (room) =>
  Array.isArray(room._endedTaskIds) ? room._endedTaskIds.length : 0
const pendingTaskCountOf = (room) => {
  if (isNil(room.controlTaskCount)) return room.controlTaskCount
  return Math.max(0, Number(room.controlTaskCount) - endedTaskCountOf(room))
}
const pendingMaterialCountOf = (room) => {
  if (isNil(room.boostingMaterialCount)) return room.boostingMaterialCount
  return Math.max(0, Number(room.boostingMaterialCount) - Number(room._endedMaterials || 0))
}
const endedNoteOf = (room) =>
  endedTaskCountOf(room) ? `已结束 ${endedTaskCountOf(room)} 个 · 平台处理中` : ''

// 面板里任务状态变更成功 → 只动这一张卡：先本地扣减，再 refresh=true 立即重拉
const onTaskChanged = (payload) => {
  const advertiserId = String(payload?.advertiserId || taskDialogAdvertiserId.value || '')
  const card = cards.value.find((item) => String(item.advertiserId) === advertiserId)
  if (!card) return
  const action = String(payload?.action || '').toUpperCase()
  if (!TASK_END_ACTIONS.has(action)) {
    // 恢复/编辑等：结束标记失效，清掉后按服务端最新值展示
    card._endedTaskIds = []
    card._endedMaterials = 0
    card._endedBaseCount = 0
  } else {
    if (!isNil(card.controlTaskCount) && !card._endedBaseCount) {
      card._endedBaseCount = Number(card.controlTaskCount)
    }
    const merged = new Set([...(card._endedTaskIds || []), ...(payload?.taskIds || []).map(String)])
    card._endedTaskIds = [...merged]
    card._endedMaterials = Number(card._endedMaterials || 0) + Number(payload?.materialCount || 0)
  }
  // 在途时等它落地，再把下次到点提前到最近一拍，避免丢失这次刷新
  card._nextRunAt = 0
  fetchCard(card, { force: true })
}

// 服务端计数已扣掉这些任务（快照跟上）→ 清本地标记，避免长期少算
const reconcileEndedTasks = (card) => {
  const ended = endedTaskCountOf(card)
  if (!ended || isNil(card.controlTaskCount)) return
  const base = Number(card._endedBaseCount || 0)
  if (base && Number(card.controlTaskCount) <= base - ended) {
    card._endedTaskIds = []
    card._endedMaterials = 0
    card._endedBaseCount = 0
  }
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

/* ---------- 回退整屏模式：旧 /dashboard/live-board 轮询（新接口未就绪时） ---------- */

const load = async (manual = false) => {
  if (legacyInFlight) {
    // 自动轮询在途时直接复用在途请求；手动刷新不能被它吞掉，
    // 等这一轮结束后再强制回源一次，保证点「刷新」一定有新结果。
    if (!manual) return legacyInFlight
    try {
      await legacyInFlight
    } catch {
      /* 上一轮失败已由它自己提示，这里继续发强制刷新 */
    }
  }
  legacyInFlight = (async () => {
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
        const waitSeconds = skip.seconds > 0 ? skip.seconds : Math.round(LEGACY_POLL_MS / 1000)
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
        cards.value = []
        errorMessage.value = data?.notes?.reason || '暂无可用快照，请稍后重试'
        emitBoard()
        if (manual) notifyRefresh(data)
        return
      }
      applyBoard(data)
      lastFetchAt = Date.now()
      syncCardsFromLegacy()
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
      emitBoard()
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
        cards.value = []
        errorMessage.value = `暂无可用快照，请稍后重试（${describeApiError(error)}）`
        emitBoard()
        if (manual) ElMessage.error(errorMessage.value)
        return
      }
      errorMessage.value = describeApiError(error)
      if (manual) ElMessage.error(`刷新失败：${errorMessage.value}`)
    } finally {
      if (seq === requestSeq) loading.value = false
      legacyNextAt = Math.max(Date.now() + LEGACY_POLL_MS, nextAllowedAt || 0)
      if (manual) refreshCountdown()
    }
  })()
  try {
    await legacyInFlight
  } finally {
    legacyInFlight = null
  }
}

// 回退整屏数据 -> 卡片：保持卡片对象引用，模板与按账户模式共用一套渲染
const syncCardsFromLegacy = () => {
  const prev = new Map(cards.value.map((card) => [String(card.advertiserId), card]))
  const at = parseTime(board.value?.generatedAt) || Date.now()
  const next = []
  for (const room of board.value?.rooms || []) {
    const id = String(room.advertiserId || '')
    if (!id) continue
    let card = prev.get(id)
    if (card) {
      prev.delete(id)
    } else {
      card = createCard({ advertiserId: room.advertiserId, advertiserName: room.advertiserName })
    }
    Object.assign(card, room)
    card._hasData = true
    card._updatedAt = at
    card._error = ''
    card._stale = Boolean(room.staleRefresh)
    next.push(card)
  }
  cards.value = next
}

/* ---------- 回退判定 ---------- */

// 新接口未就绪：直接切旧整屏接口（灰度期兜底），不清空已有卡片，不白屏
const switchToLegacy = (reason) => {
  if (mode.value === 'legacy') return
  mode.value = 'legacy'
  legacyReason.value = reason
  accountsState.value = { ...accountsState.value, error: '' }
  legacyNextAt = 0
  load(true)
}

/* ---------- 按账户独立刷新 ---------- */

// 账户列表每 60 秒刷新：只给 status=LIVING 的账户建卡，不再返回的账户直接移除卡片
const loadAccounts = async () => {
  if (accountsInFlight || mode.value !== 'per-account') return accountsInFlight
  accountsInFlight = (async () => {
    try {
      const data = await fetchLiveBoardAccounts({}, { silent: true })
      accountsState.value = {
        loaded: true,
        error: '',
        refreshedAt: data?.refreshedAt || data?.serverTime || null,
        stale: data?.stale === true,
      }
      applyAccounts(Array.isArray(data?.accounts) ? data.accounts : [])
      accountsNextAt = Date.now() + ACCOUNTS_INTERVAL_MS
      emitBoard()
    } catch (error) {
      // 新接口不存在 / 超时：回退旧整屏接口，保证灰度期间页面可用
      if (isFallbackError(error)) {
        switchToLegacy(`按账户接口暂不可用（${describeApiError(error)}）`)
        return
      }
      // 其它失败：保留现有卡片，下一分钟再试，不清空页面
      accountsState.value = { ...accountsState.value, error: describeApiError(error) }
      accountsNextAt = Date.now() + ACCOUNTS_INTERVAL_MS
      emitBoard()
    } finally {
      accountsInFlight = null
    }
  })()
  return accountsInFlight
}

const applyAccounts = (accounts) => {
  const prev = new Map(cards.value.map((card) => [String(card.advertiserId), card]))
  const next = []
  for (const account of accounts) {
    const id = String(account?.advertiserId || '')
    if (!id) continue
    // 只给真正在播（status=LIVING）的账户建卡：未开播/已下播的账户不再占一张卡空转
    if (String(account?.status || '').toUpperCase() !== 'LIVING') continue
    const card = prev.get(id)
    if (card) {
      prev.delete(id)
      // 仍在播：只更新账户信息，恢复可能存在的灰态；数据仍由该卡自己的计时刷新
      card.advertiserName = account.advertiserName || card.advertiserName
      card.awemeId = account.awemeId || card.awemeId
      card.awemeName = account.awemeName || card.awemeName
      card.awemeAvatar = account.awemeAvatar || card.awemeAvatar
      card.startAt = account.startAt || card.startAt
      card.accountStatus = account.status || card.accountStatus
      card._endedAt = 0
      next.push(card)
    } else {
      // 新在播账户：建卡后按它自己的开播秒数错峰首刷，不与其他卡同一秒
      next.push(createCard(account))
    }
  }
  // 本轮不再返回的账户（下播/停投）直接移除卡片，不再保留 2 分钟灰态
  cards.value = next
}

// 单卡刷新：失败/冷却只影响这张卡，保留上次成功数据并标「数据可能过期」
const fetchCard = async (card, { manual = false, force = false } = {}) => {
  if (mode.value !== 'per-account' || card._endedAt) return
  // 手动批次里的卡由计时器到点触发，所以以卡上的 _manual 标记为准
  const isManual = manual || card._manual === true
  // force：面板内结束任务后的定向重拉，必须绕过后端 45/60 秒快照缓存
  const bypassCache = isManual || force
  if (card._inFlight) {
    // 在途不发：同一张卡不叠加请求
    if (isManual) finishManual(card)
    return
  }
  card._inFlight = true
  try {
    const data = await fetchLiveBoardRoom(
      {
        // 后端查询参数是 snake_case（advertiser_id），写 camelCase 会被 FastAPI 当缺参返回 422
        advertiser_id: String(card.advertiserId),
        material_sort: materialSort.value,
        material_limit: 20,
        ...(bypassCache ? { refresh: true } : {}),
      },
      { silent: true, timeout: CARD_TIMEOUT_MS },
    )
    const room = data?.room && typeof data.room === 'object' ? data.room : null
    if (room) {
      // 就地合并：卡片对象引用不变，DOM 不重建、滚动位置不丢
      Object.assign(card, room)
      card._hasData = true
      card._updatedAt = parseTime(data?.refreshedAt || data?.serverTime) || Date.now()
      card._error = ''
      card._stale = data?.stale === true
      if (data?.screenStatus && !room.screenStatus) card.screenStatus = data.screenStatus
      // isLive=false 或缺失：该场已下播，标灰态并停止这张卡的轮询，不再空转
      if (room.isLive !== true) {
        card._endedAt = Date.now()
        card._stale = false
        card._cooldownSeconds = 0
        card._cooldownUntil = 0
        card._cooldownReason = ''
        card._nextRunAt = 0
        return
      }
      card._endedAt = 0
      reconcileEndedTasks(card)
    }
    // 后端在播判定已明确「不在播」：room=null + notLive=true，按已下播收尾并停轮询
    if (!room && data?.notLive === true) {
      card._endedAt = Date.now()
      card._stale = false
      card._error = ''
      card._cooldownSeconds = 0
      card._cooldownUntil = 0
      card._cooldownReason = ''
      card._nextRunAt = 0
      return
    }
    const cool = readCooldown(data)
    if (cool) {
      card._cooldownSeconds = cool.seconds
      card._cooldownUntil = Date.now() + cool.seconds * 1000
      card._cooldownReason = cool.reason
      // 本轮被跳过：保留上次数据，并明确标成可能过期
      if (!room) card._stale = true
    } else {
      card._cooldownSeconds = 0
      card._cooldownUntil = 0
      card._cooldownReason = ''
    }
    if (!room && !cool) {
      // 后端明确回 room=null：把 errors 里的原因透出，卡片给错误态 + 重试，不留骨架
      const firstError = Array.isArray(data?.errors) ? data.errors[0] : null
      card._error =
        firstError?.message || firstError?.platformMessage || '接口未返回该账户数据'
      card._stale = card._hasData
    }
    card._nextRunAt = nextRunFromServer(data?.nextRefreshAt, card._phase)
  } catch (error) {
    if (isFallbackError(error)) {
      switchToLegacy(`按账户接口暂不可用（${describeApiError(error)}）`)
      return
    }
    // 单卡超时/失败：只标记这张卡，下一分钟按它自己的秒数重试
    card._error = describeApiError(error)
    card._stale = card._hasData
    card._nextRunAt = nextPhaseAt(card._phase)
  } finally {
    card._inFlight = false
    if (isManual) finishManual(card)
    emitBoard()
  }
}

// 卡片内的「重试」：只对这张卡立即发一次请求，不等 60 秒节奏，也不影响其他卡
const retryCard = (card) => {
  if (!card || card._inFlight) return
  card._error = ''
  card._nextRunAt = 0
  fetchCard(card)
}

// 到点且不在途、不在冷却的卡才发请求（每张卡独立 60 秒）
const runDueCards = (now = Date.now()) => {
  for (const card of cards.value) {
    if (card._endedAt || card._inFlight) continue
    if (!card._manual && card._cooldownUntil && now < card._cooldownUntil) continue
    if (card._nextRunAt > now) continue
    fetchCard(card)
  }
}

const finishManual = (card) => {
  card._manual = false
  if (manualPending > 0) manualPending -= 1
  if (card._error) manualFailed += 1
  else manualOk += 1
  if (manualPending > 0) return
  const parts = [`已刷新 ${manualOk} 个直播间`]
  if (manualFailed) {
    parts.push(`${manualFailed} 个读取失败，已保留该卡上次数据`)
    ElMessage.warning(parts.join(' · '))
  } else {
    ElMessage.success(parts.join(' · '))
  }
}

// 手动刷新：所有卡各自错峰约 1 秒触发，不合并回整屏请求
const manualRefreshAll = () => {
  if (mode.value === 'legacy') return load(true)
  const now = Date.now()
  const targets = cards.value.filter((card) => !card._endedAt && !card._inFlight)
  if (!targets.length) {
    // 没有可刷新的卡（还没拉到账户 / 全在途）：补一次账户列表，避免按钮无反应
    accountsNextAt = 0
    return loadAccounts()
  }
  manualPending = targets.length
  manualOk = 0
  manualFailed = 0
  targets.forEach((card, index) => {
    card._manual = true
    card._nextRunAt = now + index * MANUAL_STAGGER_MS
  })
  runDueCards(now)
}

/* ---------- 对外 board（直播盯盘页的选择器与四个统计共用） ---------- */

const emitBoard = () => {
  const liveCards = cards.value.filter((card) => card._hasData && !card._endedAt)
  const latest = latestUpdatedAt()
  if (mode.value === 'legacy') {
    emit('board-loaded', {
      ...board.value,
      rooms: liveCards,
      liveCount: liveCards.length,
    })
    return
  }
  const failedCards = cards.value.filter((card) => card._error && !card._endedAt)
  // 账户列表正常返回且确实没有在播账户：合法空态，不能被当成「取数失败」
  const accountsEmpty = accountsState.value.loaded && !cards.value.length
  emit('board-loaded', {
    // 还没出数据的卡也放进去：选择器要知道这些直播间存在，统计仍按有数据的卡计算
    rooms: cards.value.filter((card) => !card._endedAt && (card._hasData || !card._error)),
    skipped: failedCards.map((card) => ({
      advertiserId: card.advertiserId,
      advertiserName: card.advertiserName,
      reason: card._error,
      reasonKind: 'error',
    })),
    liveCount: liveCards.length,
    generatedAt: latest ? new Date(latest).toISOString() : null,
    hasSnapshot: liveCards.length > 0 || accountsEmpty,
    notes: accountsState.value.error
      ? { reason: `在播账户列表读取失败：${accountsState.value.error}` }
      : !liveCards.length && cards.value.length
        ? { reason: '各账户首轮数据正在读取（按开播秒数错峰），请稍候自动更新' }
        : {},
    statusProbeIntervalSeconds: 60,
    sampleIntervalSeconds: 300,
    refreshMode: mode.value,
  })
}

/* ---------- 计时器 ---------- */

// 下次自动刷新的时刻（仅回退整屏模式展示）
const refreshCountdown = () => {
  if (!legacyNextAt) {
    countdown.value = Math.round(LEGACY_POLL_MS / 1000)
    return
  }
  countdown.value = Math.max(0, Math.round((legacyNextAt - Date.now()) / 1000))
}

// 页面隐藏时所有计时都不干活（不请求、不改状态）；恢复时补一轮
const tick = () => {
  if (document.hidden) return
  const now = Date.now()
  if (mode.value === 'legacy') {
    if (!legacyInFlight && now >= legacyNextAt) load()
    refreshCountdown()
    return
  }
  if (!accountsInFlight && accountsNextAt && now >= accountsNextAt) loadAccounts()
  runDueCards(now)
}

const onVisibilityChange = () => {
  if (document.hidden) return
  if (mode.value === 'legacy') {
    refreshCountdown()
    if (Date.now() < nextAllowedAt) return
    if (!lastFetchAt || Date.now() - lastFetchAt >= LEGACY_POLL_MS) load()
    return
  }
  // 恢复：账户列表立即补一次，各卡按 400ms 错峰补一轮（在途的跳过）
  loadAccounts()
  const now = Date.now()
  let index = 0
  for (const card of cards.value) {
    if (card._endedAt || card._inFlight) continue
    card._nextRunAt = now + index * RESUME_STAGGER_MS
    index += 1
  }
  runDueCards(now)
}

onMounted(() => {
  // 先拉在播账户列表建卡，各卡再按自己的开播秒数错峰首刷
  loadAccounts()
  tickTimer = setInterval(tick, 1000)
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange)
  clearInterval(tickTimer)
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

/* 回退整屏模式：明确标出当前不是按账户刷新，悬停可看原因 */
.live-board__legacy {
  color: var(--qc-warning);
  cursor: help;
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
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 4px 12px rgba(16, 24, 40, 0.05);
  transition: box-shadow 0.18s ease;
}

/* 静态阴影拉开卡片层次，hover 仅加深阴影，不改布局 */
.lb-card:hover {
  box-shadow: 0 2px 4px rgba(16, 24, 40, 0.06), 0 10px 24px rgba(16, 24, 40, 0.1);
}

/* 预算耗尽：卡片保留但整卡加红色描边，与「投放中（绿）/已暂停（灰）」一眼区分 */
.lb-card--budget {
  border-color: rgba(179, 38, 30, 0.45);
  border-left-width: 3px;
  background: var(--qc-danger-soft);
}

/* 按账户刷新后的单卡状态：等待首刷 / 数据可能过期 / 已下播灰态 */
.lb-card--pending {
  background: var(--qc-inset);
}

.lb-card--stale:not(.lb-card--budget) {
  border-color: rgba(162, 98, 0, 0.35);
}

.lb-card--ended {
  opacity: 0.6;
  background: var(--qc-inset);
}

/* 卡片内的「更新于 / 过期 / 冷却」一行：只描述这张卡自己的新鲜度 */
.lb-card__freshness {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: -4px;
  font-size: 11.5px;
}

.lb-card__updated {
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
}

.lb-card__updated--pending {
  color: var(--qc-ink-3);
}

.lb-card__refreshing {
  font-size: 11px;
  color: var(--qc-primary);
}

.lb-card__skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.lb-card__skeleton-text {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}

/* 无数据时的明确状态：已下播 / 数据加载失败（带重试），不再用骨架冒充加载中 */
.lb-card__state {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: 10px 12px;
  border: 1px dashed var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
}

.lb-card__state--error {
  border-color: rgba(179, 38, 30, 0.36);
  background: var(--qc-danger-soft);
}

.lb-card__state-title {
  margin: 0;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--qc-ink-2);
}

.lb-card__state--error .lb-card__state-title {
  color: var(--qc-danger);
}

.lb-card__state-desc {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-3);
  word-break: break-word;
}

.lb-skeleton__bar {
  height: 10px;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--qc-inset), var(--qc-line), var(--qc-inset));
  background-size: 200% 100%;
  animation: lb-skeleton 1.4s ease-in-out infinite;
}

.lb-skeleton__bar--title {
  height: 14px;
  width: 46%;
}

.lb-skeleton__bar--short {
  width: 64%;
}

@keyframes lb-skeleton {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}

@media (prefers-reduced-motion: reduce) {
  .lb-skeleton__bar {
    animation: none;
  }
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

/* 本页刚结束的任务：不再算在调，但仍提示平台在处理，避免和面板状态打架 */
.lb-card__tasks-ended {
  padding: 0 6px;
  border-radius: 3px;
  background: var(--qc-warning-soft);
  font-size: 11px;
  color: var(--qc-warning);
  white-space: nowrap;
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
