<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">直播间盯盘</h1>
        <p v-if="viewTab === 'board'" class="page__subtitle">
          只列正在直播的账号 · 数据复用直播间大屏接口（状态 60 秒探测 / 素材快照 5 分钟）
          <span v-if="board.generatedAt"> · 数据截至 {{ formatUtcDateTime(board.generatedAt) }}</span>
        </p>
        <p v-else class="page__subtitle">
          按开播日复盘直播场次 · 场次指标取平台口径，素材消耗按小时桶估算；
          AIGC / AI成片当前无接口，合并展示，真实 token 校准前场次指标待校准
        </p>
      </div>
    </div>

    <div class="view-switch" role="tablist" aria-label="直播间盯盘视图">
      <button
        type="button"
        role="tab"
        class="view-switch__item"
        :class="{ 'is-active': viewTab === 'board' }"
        :aria-selected="viewTab === 'board'"
        data-testid="live-tab-board"
        @click="viewTab = 'board'"
      >
        直播盯盘
      </button>
      <button
        type="button"
        role="tab"
        class="view-switch__item"
        :class="{ 'is-active': viewTab === 'analysis' }"
        :aria-selected="viewTab === 'analysis'"
        data-testid="live-tab-analysis"
        @click="viewTab = 'analysis'"
      >
        直播分析
      </button>
    </div>

    <CaliberStatusBanner />

    <section v-if="viewTab === 'board'" class="panel picker">
      <div class="panel__head picker__head">
        <div class="picker__title">
          <h2 class="panel__title">选择直播间</h2>
          <span class="tag-soft">{{ allRooms.length }} 个直播间</span>
          <div v-if="budgetWarnings.length" class="picker__budget-alert">
            <span v-for="item in budgetWarnings" :key="item.advertiserId">{{ item.text }}</span>
          </div>
          <div v-if="balanceWarning" class="picker__balance-alert">
            {{ balanceWarning.text }}
          </div>
        </div>
        <span class="picker__hint">可单选 / 多选，多选按点击顺序排列；不选 = 全部在播直播间</span>
      </div>
      <div class="panel__body picker__body">
        <el-select
          v-model="selectedIds"
          class="picker__select"
          multiple
          collapse-tags
          collapse-tags-tooltip
          clearable
          filterable
          placeholder="不选 = 展示全部在播直播间"
          :no-data-text="loaded ? '当前没有正在直播的直播间' : '正在读取在播直播间…'"
        >
          <!-- 有日预算预警时接管标签渲染：风险店铺的店铺按钮变红并闪烁，预警消失后回到默认样式 -->
          <template v-if="budgetWarningIds.size" #tag="{ data, deleteTag, selectDisabled }">
            <div
              v-for="item in data"
              :key="item.value"
              class="el-select__selected-item picker__tag"
            >
              <el-tag
                type="info"
                effect="light"
                :closable="!selectDisabled && !item.isDisabled"
                :disable-transitions="true"
                :class="{ 'picker__tag--budget-warn': budgetWarningIds.has(String(item.value)) }"
                @close="deleteTag($event, item)"
              >
                <span class="el-select__tags-text">{{ item.currentLabel }}</span>
              </el-tag>
            </div>
          </template>
          <el-option
            v-for="room in allRooms"
            :key="room.advertiserId"
            :label="roomLabel(room)"
            :value="room.advertiserId"
          >
            <span class="picker__option">
              <!-- 头像优先取后端返回的抖音号头像，取不到时由 RoomAvatar 用首字占位，绝不出现裂图 -->
              <RoomAvatar
                size="sm"
                :src="room.awemeAvatar || room.roomAvatar"
                :name="room.roomTitle || room.anchorName || room.advertiserName"
              />
              <span class="picker__option-label">{{ roomLabel(room) }}</span>
            </span>
          </el-option>
        </el-select>
        <span v-if="limitSkipped.length" class="picker__limit">
          另有 {{ limitSkipped.length }} 个在播直播间未返回（大屏单次最多展示 {{ allRooms.length }} 个）
        </span>
      </div>
    </section>

    <section v-if="viewTab === 'board'" class="stats">
      <article
        v-for="item in statItems"
        :key="item.key"
        class="stat"
        :class="{ 'stat--warn': item.warn }"
      >
        <div class="stat__head">
          <span class="stat__label">{{ item.label }}</span>
          <el-tooltip :content="item.tip" placement="top" :show-after="150">
            <el-icon class="stat__help"><QuestionFilled /></el-icon>
          </el-tooltip>
        </div>
        <div class="stat__value num">
          <QcUnavailable
            v-if="boardUnavailable"
            :value="null"
            :reason="board.notes?.reason || '本次取数超时或失败，且该账户范围还没有成功过的数据'"
            kind="snapshot"
          />
          <template v-else>{{ item.value }}</template>
        </div>
        <div class="stat__sub">{{ item.sub }}</div>
        <div v-if="item.key === 'newMaterials' && unknownJoinTotal > 0" class="stat__more">
          <el-button link type="primary" size="small" @click="openUnknownDialog">
            查看明细
          </el-button>
        </div>
      </article>
    </section>

    <LiveBoardPanel
      v-if="viewTab === 'board'"
      :selected-ids="selectedIds"
      @board-loaded="handleBoardLoaded"
    />

    <LiveAnalysisPanel v-else-if="viewTab === 'analysis'" />

    <el-dialog
      v-model="unknownVisible"
      title="入池时间未知素材明细"
      width="1080px"
      top="6vh"
    >
      <div class="muted unknown-hint">
        共 {{ unknownTotal }} 条，与卡片「另有 {{ unknownJoinTotal }} 条」同口径；
        原因按素材字段判定，不做推测。
      </div>
      <el-table
        v-loading="unknownLoading"
        :data="unknownRows"
        size="small"
        max-height="460"
        border
      >
        <el-table-column prop="advertiserName" label="账户" min-width="130">
          <template #default="{ row }">
            {{ row.advertiserName || row.advertiserId }}
          </template>
        </el-table-column>
        <el-table-column prop="materialId" label="素材 ID" min-width="150" />
        <el-table-column
          prop="title"
          label="素材名"
          min-width="160"
          show-overflow-tooltip
        />
        <el-table-column label="在投" width="64" align="center">
          <template #default="{ row }">{{ row.inPlan ? '是' : '否' }}</template>
        </el-table-column>
        <el-table-column prop="materialStatus" label="素材状态" width="112" />
        <el-table-column prop="auditStatus" label="审核状态" width="100" />
        <el-table-column label="可见" width="64" align="center">
          <template #default="{ row }">
            <span :class="{ 'unknown-gone': !row.seen }">{{ row.seen ? '是' : '否' }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="lastSeenAt" label="最后可见" width="150" />
        <el-table-column prop="poolJoinedAt" label="入池时间" width="150">
          <template #default="{ row }">{{ row.poolJoinedAt || '—' }}</template>
        </el-table-column>
        <el-table-column prop="poolJoinedSource" label="入池来源" width="128">
          <template #default="{ row }">{{ row.poolJoinedSource || '—' }}</template>
        </el-table-column>
        <el-table-column label="原因" width="170">
          <template #default="{ row }">
            <el-tooltip :content="row.reasonCode" placement="top" :show-after="150">
              <span>{{ row.reasonLabel }}</span>
            </el-tooltip>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="unknownError" class="muted unknown-hint">{{ unknownError }}</div>
      <div class="unknown-pager">
        <el-pagination
          :current-page="unknownPage"
          :page-size="unknownPageSize"
          :page-sizes="unknownPageSizes"
          :total="unknownTotal"
          layout="total, sizes, prev, pager, next, jumper"
          small
          background
          @current-change="handleUnknownPageChange"
          @size-change="handleUnknownSizeChange"
        />
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { QuestionFilled } from '@element-plus/icons-vue'

import RoomAvatar from '@/components/common/RoomAvatar.vue'
import CaliberStatusBanner from '@/components/common/CaliberStatusBanner.vue'
import QcUnavailable from '@/components/common/QcUnavailable.vue'

import LiveBoardPanel from '@/components/dashboard/LiveBoardPanel.vue'
import LiveAnalysisPanel from '@/components/dashboard/LiveAnalysisPanel.vue'
import { fetchUnknownJoinMaterials } from '@/api/modules/ops'
import { useAccountStore } from '@/stores/account'
import { balanceWarningSummaryOf } from '@/utils/balanceWarning'
import { budgetUsageOf, budgetWarningText, isBudgetWarning } from '@/utils/budgetWarning'
import { formatUtcDateTime } from '@/utils/format'

const DEFAULT_NEW_MATERIAL_TIP =
  '当天新增素材：各账户今天新入池素材数之和（按素材 ID 去重），分「已加入投放」与「未加入投放」两档。入池时间是写入一次后固定的值：老素材取素材报表创建时间（material_create_time_v2 / 素材库 create_time），部署后首次观测到加入投放的新素材取当时的观测时间，不依赖反复回写；历史行绝不用部署后的时间重新标记。平台与本地都拿不到时间的素材记为「入池时间未知」，不计入当天新增并单独提示。未加入投放的素材全域也会自动测并消耗，但不可调控（不能追投）。'

const board = ref({ rooms: [], skipped: [], notes: {}, generatedAt: null })
const selectedIds = ref([])
const loaded = ref(false)
// 直播间盯盘 / 直播分析两个切分视图；分析视图独立取数，不影响盯盘轮询
const viewTab = ref('board')
const accountStore = useAccountStore()
const route = useRoute()
// 从批量调控的店铺头像跳转过来时，用 ?advertiserId= 指定默认选中的直播间
const initialRoomId = String(route.query.advertiserId || '')
let initialRoomApplied = false

const allRooms = computed(() => board.value.rooms || [])
// 日预算预警：当日消耗 ÷ 直播计划日预算 ≥ 90%；预算不限（0/空）不参与判断
const budgetWarningRooms = computed(() => allRooms.value.filter((room) => isBudgetWarning(room)))
const budgetWarningIds = computed(
  () => new Set(budgetWarningRooms.value.map((room) => String(room.advertiserId))),
)
const budgetWarnings = computed(() =>
  budgetWarningRooms.value.map((room) => ({
    advertiserId: room.advertiserId,
    text: budgetWarningText(room.advertiserName, budgetUsageOf(room)),
  })),
)
// 余额预警：阈值按店铺配置，余额复用账户列表已加载的数据；
// 文案按抖音号昵称合并成一行，取不到昵称时回退账户名
const balanceWarning = computed(() => balanceWarningSummaryOf(accountStore.accounts))
const limitSkipped = computed(() =>
  (board.value.skipped || []).filter((item) => item.reasonKind === 'limit'),
)

// 没有任何可用快照（接口超时/失败且服务端从未成功过）：统计卡显示「—」，
// 绝不能用 0 冒充「什么都没发生」，否则用户会误判为直播间全空。
const boardUnavailable = computed(() => board.value?.hasSnapshot === false)
const UNAVAILABLE_TEXT = '暂无可用快照，请稍后重试'
const statValue = (value) => (boardUnavailable.value ? '—' : value)
const statSub = (text) => (boardUnavailable.value ? UNAVAILABLE_TEXT : text)

// 统计范围：不选 = 全部在播；选了 = 只统计选中的（并按点击顺序）
const considerRooms = computed(() => {
  const ids = selectedIds.value
  if (!ids.length) return allRooms.value
  const byId = new Map(allRooms.value.map((room) => [room.advertiserId, room]))
  return ids.map((id) => byId.get(id)).filter(Boolean)
})
// 接口报错 / 超时：完全失败（skipped）与部分失败（房间带 errors）分开统计，缺数据不算失败
const errorSkipped = computed(() => {
  const items = (board.value.skipped || []).filter((item) => item.reasonKind !== 'limit')
  if (!selectedIds.value.length) return items
  const selected = new Set(selectedIds.value)
  return items.filter((item) => selected.has(item.advertiserId))
})
const partialFailedRooms = computed(() =>
  considerRooms.value.filter((room) => (room.errors || []).length),
)

const materialTotal = computed(() =>
  considerRooms.value.reduce((sum, room) => sum + (room.materialCount || 0), 0),
)
const screenTotal = computed(() =>
  considerRooms.value.reduce((sum, room) => sum + (room.materialCountScreen || 0), 0),
)
// 画面来源失败（平台 40000 等）：统计里标「暂不可用（—）」，不能用 0 冒充「本场没有画面」
const screenUnavailableCount = computed(
  () => considerRooms.value.filter((room) => room.screenStatus?.available === false).length,
)
const newMaterialTotal = computed(() =>
  considerRooms.value.reduce((sum, room) => sum + (room.newMaterialCount || 0), 0),
)
const newMaterialAddedTotal = computed(() =>
  considerRooms.value.reduce((sum, room) => sum + (room.newMaterialAddedCount || 0), 0),
)
const newMaterialUnaddedTotal = computed(() =>
  considerRooms.value.reduce((sum, room) => sum + (room.newMaterialUnaddedCount || 0), 0),
)
const materialPoolUnaddedTotal = computed(() =>
  considerRooms.value.reduce((sum, room) => sum + (room.materialPoolUnadded || 0), 0),
)
const newMaterialPendingNote = computed(() => {
  const pending = considerRooms.value.filter((room) => room.newMaterialNote)
  return pending.length ? pending[0].newMaterialNote : ''
})
// 时间未知的历史素材不计入「当天新增」，界面上要显式说明
const newMaterialJoinUnknownNote = computed(() => {
  const rooms = considerRooms.value.filter((room) => room.newMaterialJoinUnknownNote)
  return rooms.length ? rooms[0].newMaterialJoinUnknownNote : ''
})
// 各账户拆分：卡片总数 = 各账户之和，方便逐个账户与千川后台核对
const newMaterialBreakdown = computed(() => {
  const items = considerRooms.value
    .filter((room) => (room.newMaterialCount || 0) > 0)
    .map((room) => `${room.advertiserName || room.advertiserId} ${room.newMaterialCount}`)
  if (!items.length) return ''
  const shown = items.slice(0, 6).join(' · ')
  return `分账户：${shown}${items.length > 6 ? ` 等 ${items.length} 个账户` : ''}`
})

// 入池时间未知：卡片「另有 N 条」旁边给「查看明细」入口，用户可自查是报表没给还是素材已消失
const unknownJoinTotal = computed(() =>
  considerRooms.value.reduce((sum, room) => sum + (room.newMaterialJoinUnknownCount || 0), 0),
)
const UNKNOWN_REASON_LABELS = {
  MATERIAL_GONE: '素材已不可见/已删除',
  MATERIAL_INVALID: '素材已删除或审核不通过',
  REPORT_NO_CREATE_TIME: '平台报表未返回创建时间',
  UNKNOWN: '字段缺失，无法判定',
}
// 明细口径：卡片「另有 N 条」是逐账户统计，明细只能取当前统计范围内的账户，
// 否则「全部在播」会把没在播的账户也算进来，条数必然大于卡片。
const unknownScopeIds = computed(() =>
  considerRooms.value.map((room) => String(room.advertiserId || '')).filter(Boolean),
)
// 只有一个账户时按后端可选参数 advertiserId 传单账户口径；多账户仍由 advertiser_ids 承载
const unknownAdvertiserId = computed(() =>
  unknownScopeIds.value.length === 1 ? unknownScopeIds.value[0] : undefined,
)
const unknownVisible = ref(false)
const unknownLoading = ref(false)
const unknownError = ref('')
const unknownRows = ref([])
const unknownTotal = ref(0)
const unknownPage = ref(1)
const unknownPageSize = ref(10)
const unknownPageSizes = [10, 20, 50]

const loadUnknownMaterials = async () => {
  unknownLoading.value = true
  unknownError.value = ''
  try {
    const data = await fetchUnknownJoinMaterials({
      advertiser_ids: unknownScopeIds.value.length ? unknownScopeIds.value.join(',') : 'all',
      // 单账户范围带上 advertiserId（后端可选参数，未就绪时会被忽略，前端不本地凑数）
      advertiserId: unknownAdvertiserId.value,
      page: unknownPage.value,
      pageSize: unknownPageSize.value,
    })
    unknownRows.value = (data.items || []).map((row) => ({
      ...row,
      reasonLabel: UNKNOWN_REASON_LABELS[row.reasonCode] || row.reasonCode,
    }))
    unknownTotal.value = data.total || 0
  } catch (err) {
    unknownRows.value = []
    unknownTotal.value = 0
    unknownError.value = err?.message || '明细加载失败'
  } finally {
    unknownLoading.value = false
  }
}

const openUnknownDialog = () => {
  unknownVisible.value = true
  unknownPage.value = 1
  loadUnknownMaterials()
}

const handleUnknownPageChange = (page) => {
  unknownPage.value = page
  loadUnknownMaterials()
}

const handleUnknownSizeChange = (size) => {
  unknownPageSize.value = size
  unknownPage.value = 1
  loadUnknownMaterials()
}
const failureTotal = computed(
  () => errorSkipped.value.length + partialFailedRooms.value.length,
)

const roomLabel = (room) => `${room.advertiserName || room.advertiserId} | ${room.materialCount ?? 0} 条`

const failureSub = computed(() => {
  if (!failureTotal.value) return '接口均正常返回'
  const parts = []
  if (errorSkipped.value.length) parts.push(`完全失败 ${errorSkipped.value.length}`)
  if (partialFailedRooms.value.length) parts.push(`部分失败 ${partialFailedRooms.value.length}`)
  return parts.join(' · ')
})

const statItems = computed(() => [
  {
    key: 'rooms',
    label: '全部直播间数',
    value: statValue(considerRooms.value.length),
    sub: statSub(selectedIds.value.length ? `已选 ${selectedIds.value.length} 个` : '全部在播'),
    tip: '统计范围内的在播直播间数：不选 = 全部在播账户；选了 = 只数选中的直播间。',
  },
  {
    key: 'materials',
    label: '全部素材数',
    value: statValue(materialTotal.value),
    sub: statSub(
      screenUnavailableCount.value
        ? `含「直播间画面」${screenTotal.value} 行 · ${screenUnavailableCount.value} 个账户画面暂不可用（—）`
        : `含「直播间画面」${screenTotal.value} 行`,
    ),
    tip:
      board.value.notes?.materialCount ||
      '各直播间本场素材条数之和，与大屏卡片「共 N 条」同一口径：只统计本场有过消耗（报表里出现过）的素材行，直播视频素材去重行 + 1 行「直播间画面」+ 未知素材行；不含已抓取但本场零消耗的素材，也不含商品素材。',
  },
  {
    key: 'newMaterials',
    label: '当天新增素材数',
    value: statValue(newMaterialTotal.value),
    sub: statSub(
      [
        newMaterialPendingNote.value ||
          `已加入投放 ${newMaterialAddedTotal.value} · 未加入投放 ${newMaterialUnaddedTotal.value}（池内未加入 ${materialPoolUnaddedTotal.value}）`,
        newMaterialBreakdown.value,
        newMaterialJoinUnknownNote.value,
      ]
        .filter(Boolean)
        .join('；'),
    ),
    tip: board.value.notes?.newMaterial || DEFAULT_NEW_MATERIAL_TIP,
  },
  {
    key: 'failures',
    label: '读取失败数',
    value: statValue(failureTotal.value),
    sub: statSub(failureSub.value),
    warn: !boardUnavailable.value && failureTotal.value > 0,
    tip:
      board.value.notes?.readFailure ||
      '只统计接口报错 / 超时导致读不到数据的账户；接口正常返回但没有素材、没有消耗不算失败。',
  },
])

const handleBoardLoaded = (data) => {
  board.value = data || {}
  loaded.value = true
  // 选中后又被刷新掉的直播间（下播 / 读取失败）自动剔除，避免统计里出现幽灵项
  const alive = new Set((data?.rooms || []).map((room) => room.advertiserId))
  selectedIds.value = selectedIds.value.filter((id) => alive.has(id))
  // 从批量调控头像跳转：首屏自动选中对应直播间（下播或读不到则保持全部在播）
  if (!initialRoomApplied && initialRoomId) {
    initialRoomApplied = true
    if (!selectedIds.value.length && alive.has(initialRoomId)) {
      selectedIds.value = [initialRoomId]
    }
  }
}
</script>

<style scoped>
/* 切分视图：细线下划线 tab，和页面纸面风格一致，不额外套卡片 */
.view-switch {
  display: flex;
  align-items: center;
  gap: 2px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--qc-line);
}

.view-switch__item {
  margin-bottom: -1px;
  padding: 8px 18px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: none;
  color: var(--qc-ink-3);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  cursor: pointer;
  transition: color 0.15s, border-color 0.15s;
}

.view-switch__item:hover {
  color: var(--qc-ink);
}

.view-switch__item.is-active {
  border-bottom-color: var(--qc-ink);
  color: var(--qc-ink);
  font-weight: 700;
}

.picker {
  margin-bottom: 16px;
}

.picker__head {
  flex-wrap: wrap;
}

.picker__title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.picker__hint {
  font-size: 12px;
  color: var(--qc-ink-3);
}

/* 日预算预警：红字放在「选择直播间 N 个在播」右侧 */
.picker__budget-alert {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  font-weight: 600;
  line-height: 18px;
  color: var(--qc-danger, #f04438);
}

/* 余额预警：红字 + 前置红灯，呼吸式渐显渐隐，不跳变 */
.picker__balance-alert {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: 0.01em;
  color: var(--qc-danger, #f04438);
  animation: balance-text-breathe 2.4s ease-in-out infinite;
}

.picker__balance-alert::before {
  content: '';
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--qc-danger, #b3261e);
  flex: none;
}

@keyframes balance-text-breathe {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.45;
  }
}

/* 风险店铺的店铺按钮：红色 + 一闪一闪，预警消失后不再挂这个类，自动回到默认灰底标签 */
:deep(.el-tag.picker__tag--budget-warn) {
  background: var(--qc-danger, #f04438);
  border-color: var(--qc-danger, #f04438);
  color: #fff;
  font-weight: 600;
  animation: picker-tag-blink 1.05s ease-in-out infinite;
}

:deep(.el-tag.picker__tag--budget-warn .el-tag__close) {
  color: #fff;
}

:deep(.el-tag.picker__tag--budget-warn .el-tag__close:hover) {
  background: rgba(255, 255, 255, 0.24);
  color: #fff;
}

@keyframes picker-tag-blink {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.35;
  }
}

.picker__body {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.picker__select {
  width: 460px;
  max-width: 100%;
}

.picker__option {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.picker__option-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.picker__limit {
  font-size: 12px;
  color: var(--qc-warning, #b45309);
}

/* 统计条：不再是一排卡片，改用细线分隔的指标带，同屏更清爽 */
.stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--qc-line);
}

.stat {
  background: none;
  border: 0;
  border-right: 1px solid var(--qc-line);
  border-radius: 0;
  box-shadow: none;
  padding: 14px 18px 14px 0;
}

.stat:last-child {
  border-right: 0;
  padding-right: 0;
}

.stat--warn {
  background: none;
}

.stat__head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.stat__label {
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--qc-ink-3);
}

.stat__help {
  font-size: 12px;
  color: var(--qc-ink-3);
  cursor: help;
}

.stat__value {
  margin-top: 7px;
  font-size: 28px;
  font-weight: 700;
  letter-spacing: -0.035em;
  line-height: 1;
}

.stat--warn .stat__label {
  color: var(--qc-danger);
}

.stat--warn .stat__value {
  color: var(--qc-danger);
}

.stat__sub {
  margin-top: 6px;
  font-size: 11px;
  color: var(--qc-ink-3);
}

/* 「另有 N 条」后面的明细入口 */
.stat__more {
  margin-top: 4px;
}

.unknown-hint {
  margin-bottom: 8px;
  font-size: 12px;
}

.unknown-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 10px;
}

.unknown-gone {
  color: var(--qc-danger, #f04438);
}

@media (max-width: 980px) {
  .stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
