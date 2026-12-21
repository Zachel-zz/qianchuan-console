<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">批量调控</h1>
        <p class="page__subtitle">
          预览 → 二次确认 → 逐条执行 → 审计；真实执行开关打开后会调用千川 control_task/create
        </p>
      </div>
    </div>

    <div class="batch__account">
      <span class="batch__account-label">店铺</span>
      <el-select
        :model-value="selectedBatchAccountId"
        placeholder="选择要操作的店铺"
        style="width: 300px"
        filterable
        @update:model-value="accountStore.setAccount"
      >
        <el-option
          v-for="item in accountStore.authorizedAccounts"
          :key="item.advertiserId"
          :label="item.name"
          :value="item.advertiserId"
        >
          <span class="batch__account-option">
            <span
              class="batch__account-avatar"
              :class="{ 'is-live': isAccountLive(item) }"
            >
              <RoomAvatar size="sm" :src="item.deliveryAnchorAvatar" :name="item.name" />
              <span
                v-if="isAccountLive(item)"
                class="batch__account-live-dot"
                aria-hidden="true"
              />
            </span>
            <span class="batch__account-option-name">{{ item.name }}</span>
          </span>
        </el-option>
      </el-select>
      <span v-if="budgetWarningMessage" class="batch__budget-alert">
        {{ budgetWarningMessage }}
      </span>
      <div v-if="balanceWarning" class="batch__balance-alert">
        {{ balanceWarning.text }}
      </div>
    </div>

    <el-alert
      v-if="accountStore.currentAccount?.authStatus === 'pending'"
      class="batch__gate"
      type="error"
      :closable="false"
      show-icon
      title="该账户无权限，不能执行批量调控"
      description="请切换到有权限的账户。"
    />

    <template v-if="canOperate">
      <el-tabs v-model="activePane" class="batch__tabs">
        <el-tab-pane label="直播素材·画面追投" name="live">
          <section class="panel">
            <div class="panel__body batch__account-body">
              <!-- 与经营分析账户列表同一组件、同一数据口径（/dashboard/overview，直播视图·今天） -->
              <AccountTable
                v-loading="accountOverviewLoading"
                :accounts="accountTableRows"
                view="live"
                variant="batch"
                :editable="true"
                :edit-meta="planEditMeta"
                :show-drill="false"
                :speed-states="speedStates"
                @materials="openAccountMaterials"
                @room="handleRoomJump"
                @edit-field="handlePlanFieldEdit"
                @speed="handleOpenSpeed"
                @speed-stop="handleStopSpeed"
                @speed-end="handleEndSpeed"
              />

              <!-- 本场块：与直播盯盘同一份 live-board 数据；未在播只留一行说明 -->
              <LiveSessionStats
                :room="sessionRoom || {}"
                :budget="accountOverviewRow?.dailyBudget ?? null"
                :budget-unlimited="Boolean(accountOverviewRow?.budgetUnlimited)"
                :visible="showSessionStats"
              />

              <el-alert
                v-if="!currentAccount.deliveryPlanId"
                class="batch__hint"
                type="warning"
                :closable="false"
                show-icon
                title="当前账户没有在投直播主计划"
                description="乘方下每个抖音号仅一条直播主计划；计划未创建或未授权时不能追投。"
              />
            </div>
          </section>

          <!-- 切片行：替换原「新建追投任务」按钮位置，一次只展示一个切片 -->
          <div class="batch__slices" role="tablist" aria-label="直播素材切片">
            <button
              v-for="item in LIVE_SLICES"
              :key="item.key"
              type="button"
              role="tab"
              class="batch__slice"
              :class="{ 'is-active': liveSlice === item.key }"
              :aria-selected="liveSlice === item.key"
              @click="liveSlice = item.key"
            >
              {{ item.title }}
            </button>
          </div>

          <LiveSessionBoards
            :key="`${currentAccount.advertiserId}-${boardsVersion}`"
            :slice="liveSlice"
            :advertiser-id="currentAccount.advertiserId"
            :plan-id="livePlanId"
            :room-material-id="liveRoomMaterialId"
            :room-avatar="liveRoomAvatar"
            :room-anchor-name="liveRoomAnchorName"
            @boost-screen="handleBoostScreen"
            @boost-material="handleBoostMaterial"
            @boost-materials="handleBoostMaterials"
            @locate-task="handleLocateTask"
          />

          <!-- 切片保活：首次打开后常驻，来回切换不重复挂载回源 -->
          <section
            v-if="visitedSlices.has('tasks')"
            v-show="liveSlice === 'tasks'"
            class="panel batch__tasks"
          >
            <div class="panel__head">
              <h2 class="panel__title">调控中任务</h2>
              <span class="muted" style="font-size: 12px">
                展开行可查看素材明细并编辑任务；单元格右侧小图标可直接改单列
              </span>
            </div>
            <div class="panel__body">
              <ControlTaskInlineTable
                ref="liveTaskRef"
                :advertiser-id="currentAccount.advertiserId"
                @loaded="liveTaskItems = $event.items"
              />
            </div>
          </section>

          <section
            v-if="visitedSlices.has('recoverable')"
            v-show="liveSlice === 'recoverable'"
            class="panel batch__tasks"
          >
            <div class="panel__head">
              <h2 class="panel__title">可恢复任务</h2>
              <span class="muted" style="font-size: 12px">
                本系统手动暂停的任务，长期保留；恢复或删除后移出本池（删除只删本地记录）
              </span>
            </div>
            <div class="panel__body">
              <ControlTaskInlineTable
                ref="recoverableTaskRef"
                mode="recoverable"
                :advertiser-id="currentAccount.advertiserId"
                @restored="handleTaskRestored"
              />
            </div>
          </section>

          <section v-if="liveSlice === 'logs'" class="panel batch__tasks">
            <div class="panel__head">
              <h2 class="panel__title">调控日志</h2>
              <span class="muted" style="font-size: 12px">自动规则设置变更审计 · 当前店铺</span>
            </div>
            <div class="panel__body">
              <ScenarioLogs :advertiser-id="currentAccount.advertiserId" />
            </div>
          </section>
        </el-tab-pane>

        <!-- 商品：与商品库同一份数据；视图/切片骨架 + 商品视图 + 计划视图调控
             lazy：该面板要挂商品库表格且挂载即拉数据，进页时先不挂，切到本页签再挂 -->
        <el-tab-pane label="商品追投" name="product" lazy>
          <ProductBoostPanel
            ref="productPanelRef"
            @edit-plan="handleProductPlanEdit"
            @oneclick-plan="handleProductOneclick"
            @boost-plan="handleProductBoost"
          >
            <template #config>
              <p v-if="!selectedProductPlan" class="muted">
                点击左侧商品自选计划的「编辑」，把计划带入这里做计划级调控。
              </p>
              <template v-else>
                <div class="batch__plan-card">
                  <div class="batch__plan-name">{{ selectedProductPlan.name || '未命名计划' }}</div>
                  <div class="mono muted">{{ selectedProductPlan.planId }}</div>
                  <div class="batch__plan-meta">
                    <span>预算 ¥{{ formatMoneyOrDash(selectedProductPlan.budget) }}</span>
                    <span>净成交ROI {{ formatRoiOrDash(selectedProductPlan.roi) }}</span>
                  </div>
                  <div class="batch__plan-meta">
                    <span>{{ selectedProductPlan.planTypeLabel || '商品自选' }}</span>
                    <span>{{ selectedProductPlan.statusLabel || '状态未知' }}</span>
                  </div>
                </div>

                <el-form label-position="top" size="default">
                  <el-form-item label="操作类型">
                    <el-radio-group v-model="actionType" @change="handleActionChange">
                      <el-radio-button v-for="item in ACTION_OPTIONS" :key="item.value" :value="item.value">
                        {{ item.label }}
                      </el-radio-button>
                    </el-radio-group>
                  </el-form-item>
                  <el-form-item :label="`目标${actionLabel}`">
                    <el-select
                      v-if="actionType === 'status'"
                      v-model="actionValue"
                      placeholder="选择目标状态"
                      style="width: 100%"
                    >
                      <el-option label="开启投放" value="enable" />
                      <el-option label="暂停计划" value="disable" />
                    </el-select>
                    <el-input
                      v-else
                      v-model="actionValue"
                      type="number"
                      :placeholder="currentAction.placeholder"
                    >
                      <template #append>{{ currentAction.unit }}</template>
                    </el-input>
                  </el-form-item>
                </el-form>

                <el-button
                  type="primary"
                  class="batch__submit"
                  :loading="previewLoading"
                  :disabled="!actionValue"
                  @click="handlePreview"
                >
                  生成变更预览
                </el-button>

                <ul class="batch__rules">
                  <li>提交预览前会强刷平台最新计划状态，不复用 60s 读缓存</li>
                  <li>单账户每小时最多 {{ systemMeta.hourlyCallLimit || 60 }} 次调用</li>
                  <li>同计划 {{ systemMeta.cooldownSeconds || 60 }} 秒冷却，防误操作</li>
                  <li>执行失败可整批回滚，执行中可中止剩余计划</li>
                  <li>全店托管计划不提供调控，接口层会直接拒绝</li>
                </ul>
              </template>
            </template>

            <template #tasks>
              <section class="panel batch__tasks">
                <div class="panel__head">
                  <h2 class="panel__title">调控任务</h2>
                  <span class="muted" style="font-size: 12px">
                    {{ selectedProductPlan ? selectedProductPlan.name : '先在上方计划视图选择计划' }}
                  </span>
                </div>
                <div class="panel__body">
                  <ControlTaskTable
                    ref="productTaskRef"
                    :advertiser-id="currentAccount.advertiserId"
                    :plan-id="selectedProductPlan?.planId || ''"
                    marketing-goal="VIDEO_PROM_GOODS"
                    @loaded="productTaskItems = $event.items"
                  />
                </div>
              </section>
            </template>
          </ProductBoostPanel>
        </el-tab-pane>

        <!-- 自动规则放在商品追投之后。
             lazy：内部规则板块挂载即请求规则配置，不该抢直播素材页签的首屏请求 -->
        <el-tab-pane label="自动规则" name="auto" lazy>
          <AutoAutomation
            class="batch__auto"
            :sandbox="!systemMeta.boostRealExecute"
            :advertiser-id="currentAccount.advertiserId"
          />
        </el-tab-pane>
      </el-tabs>

      <BatchJobPanel
        v-if="job"
        :job="job"
        :loading="jobLoading"
        class="batch__job"
        @abort="handleAbort"
        @rollback="handleRollback"
      />

      <!-- 直播追投说明：作为「最近批次」区块的引言行，紧贴其标题上方 -->
      <ul v-if="activePane === 'live'" class="batch__rules batch__rules--intro">
        <li>放量追投：调控时长 0.5~24 小时 + 追投预算，无成本保障、无调控预算上限</li>
        <li>控成本追投：目标净成交ROI 或目标成交成本 + 日预算（平台建议预算不低于成交成本目标的 5~10 倍，仅建议不拦截）</li>
        <li>追投预算是独立预算，不占主计划日预算；主计划 10w + 追投 2w = 账户 12w</li>
        <li>本账户（同一抖音号）在投调控任务，本地保守阈值 40 个；平台是否限制尚未实测</li>
        <li>下方任务列表来自千川调控任务接口：近 7 天 + 全部「调控中」任务</li>
      </ul>

      <section class="panel">
        <div class="panel__head">
          <h2 class="panel__title">最近批次</h2>
          <el-button link type="primary" @click="loadHistory">刷新</el-button>
        </div>
        <el-table :data="history" size="small" @row-click="(row) => openJob(row.jobNo)">
          <el-table-column label="批次号" width="210">
            <template #default="{ row }"><span class="mono">{{ row.jobNo }}</span></template>
          </el-table-column>
          <el-table-column label="操作" min-width="200">
            <template #default="{ row }">{{ row.actionLabel }} {{ row.actionValue }}</template>
          </el-table-column>
          <el-table-column label="账户" min-width="180">
            <template #default="{ row }">{{ accountName(row.advertiserId) }}</template>
          </el-table-column>
          <el-table-column label="结果" width="180">
            <template #default="{ row }">
              <StatusLight
                :tone="toneOf(JOB_STATUS[row.status]?.type)"
                :label="JOB_STATUS[row.status]?.label || row.status"
              />
              <span
                class="muted"
                style="margin-left: 8px; font-size: 12px"
                :class="{ 'text-danger': row.failedCount > 0 }"
              >
                成功 {{ row.successCount }} / 失败 {{ row.failedCount }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="操作人" width="110">
            <template #default="{ row }">{{ row.operatorName }}</template>
          </el-table-column>
          <el-table-column label="时间" width="160">
            <template #default="{ row }">
              <span class="mono muted">{{ formatUtcDateTime(row.createdAt) }}</span>
            </template>
          </el-table-column>
        </el-table>
      </section>
    </template>

    <BatchPreviewDialog
      v-model="previewVisible"
      :preview="preview"
      :loading="executing"
      @confirm="handleConfirm"
    />

    <BoostDialog
      v-model="boostVisible"
      :account="currentAccount"
      :control-type="boostControlType"
      :plan-id="boostPlanId"
      :plan-name="boostPlanName"
      :active-material-ids="activeMaterialIds"
      :initial-target-type="boostInitialTargetType"
      :initial-materials="boostInitialMaterials"
      :quick-product="quickProductBoost"
      @executed="handleBoostExecuted"
    />

    <!-- 素材榜：复用直播大屏素材排行 -->
    <LiveMaterialRankDrawer v-model="accountMaterialVisible" :account="accountMaterialAccount" />

    <!-- 一键调速：一键起量 / 一键控量 -->
    <SpeedControlDialog
      v-model="speedVisible"
      :advertiser-id="currentAccount?.advertiserId || ''"
      :plan-id="speedState.planId || livePlanId"
      :plan-name="speedState.planName || livePlan?.plan?.name || ''"
      :plan-budget="speedState.planBudget ?? livePlan?.plan?.budget ?? null"
      :state="speedState"
      @done="handleSpeedDone"
      @refresh="loadSpeedState"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import {
  endSmartBoost,
  fetchJobs,
  fetchLivePlan,
  fetchLiveSpeedState,
  stopSmartControl,
  updateLivePlan,
} from '@/api/modules/batch'
import { fetchOverview, fetchLiveBoard, fetchLiveBoardStatus, fetchSystemMeta } from '@/api/modules/ops'
import BatchJobPanel from '@/components/batch/BatchJobPanel.vue'
import BatchPreviewDialog from '@/components/batch/BatchPreviewDialog.vue'
import AutoAutomation from '@/components/batch/AutoAutomation.vue'
import BoostDialog from '@/components/batch/BoostDialog.vue'
import ControlTaskTable from '@/components/batch/ControlTaskTable.vue'
import ControlTaskInlineTable from '@/components/batch/ControlTaskInlineTable.vue'
import LiveSessionBoards from '@/components/batch/LiveSessionBoards.vue'
import LiveSessionStats from '@/components/batch/LiveSessionStats.vue'
import ProductBoostPanel from '@/components/batch/ProductBoostPanel.vue'
import ScenarioLogs from '@/components/batch/ScenarioLogs.vue'
import SpeedControlDialog from '@/components/batch/SpeedControlDialog.vue'
import AccountTable from '@/components/dashboard/AccountTable.vue'
import LiveMaterialRankDrawer from '@/components/dashboard/LiveMaterialRankDrawer.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import StatusLight from '@/components/common/StatusLight.vue'
import { useBatchOperation } from '@/composables/useBatchOperation'
import { useAccountStore } from '@/stores/account'
import { ACTION_OPTIONS, JOB_STATUS } from '@/constants'
import { balanceWarningSummaryOf } from '@/utils/balanceWarning'
import { budgetUsageOf, budgetWarningText, isBudgetWarning } from '@/utils/budgetWarning'
import { formatMoneyOrDash, formatRoiOrDash, formatUtcDateTime } from '@/utils/format'

const accountStore = useAccountStore()
const route = useRoute()
const router = useRouter()

// 从直播大屏「批量调控」跳转：店铺复用 accountStore 预选，页签由路由参数带过来，
// 只做店铺级定位，不改变任何数据口径
const BATCH_TAB_NAMES = ['live', 'product', 'auto']
// 直播素材页签切片：直播间画面 → 视频 → 调控中任务 → 可恢复任务 → 调控日志
const LIVE_SLICES = [
  { key: 'screen', title: '直播间画面' },
  { key: 'videos', title: '视频' },
  { key: 'tasks', title: '调控中任务' },
  { key: 'recoverable', title: '可恢复任务' },
  { key: 'logs', title: '调控日志' },
]
const queryAdvertiserId = String(route.query.advertiserId || '')
if (queryAdvertiserId) accountStore.setAccount(queryAdvertiserId)

// 批量调控只按单账户执行：店铺下拉不提供「全部」，进页默认落在开间KEIGAN旗舰店。
// 账户列表异步返回，所以等 authorizedAccounts 就绪后再落默认值；带 ?advertiserId= 时优先用它。
const BATCH_DEFAULT_ADVERTISER_ID = '1721805372122123'
const BATCH_DEFAULT_ACCOUNT_NAME = '开间KEIGAN旗舰店'
const entryAccountId = accountStore.currentAccountId
let batchDefaultApplied = false
const stopDefaultWatch = watch(
  () => accountStore.authorizedAccounts.length,
  (count) => {
    if (batchDefaultApplied || !count) return
    batchDefaultApplied = true
    if (queryAdvertiserId) return
    const authorized = accountStore.authorizedAccounts
    const target =
      authorized.find((item) => item.advertiserId === BATCH_DEFAULT_ADVERTISER_ID) ||
      authorized.find((item) => (item.name || '').includes(BATCH_DEFAULT_ACCOUNT_NAME)) ||
      authorized[0]
    accountStore.setAccount(target.advertiserId)
  },
  { immediate: true },
)
// 离开本页还原进页时的选中账户，避免批量调控的单账号默认值影响经营分析 / 直播盯盘
onUnmounted(() => {
  stopDefaultWatch()
  if (batchDefaultApplied && !queryAdvertiserId) accountStore.setAccount(entryAccountId)
})

const {
  preview,
  job,
  previewVisible,
  previewLoading,
  executing,
  jobLoading,
  loadPreview,
  confirmExecute,
  handleAbort,
  handleRollback,
  openJob,
} = useBatchOperation()

const activePane = ref(
  BATCH_TAB_NAMES.includes(String(route.query.tab)) ? String(route.query.tab) : 'live',
)
// 切片状态放在账户维度之外：切换店铺不重置当前切片
const liveSlice = ref('screen')
// 已打开过的切片：v-if 只做首次挂载，之后用 v-show 保活，切回来不重新请求
const visitedSlices = ref(new Set([liveSlice.value]))
watch(liveSlice, (value) => {
  if (visitedSlices.value.has(value)) return
  visitedSlices.value = new Set([...visitedSlices.value, value])
})
const history = ref([])
const systemMeta = ref({})
const boostVisible = ref(false)
const boostControlType = ref('live_boost')
const boostPlanId = ref('')
const boostPlanName = ref('')
// 单行追投与多选批量追投共用同一个「快速激活素材」弹窗，区别只是预填素材数量
const selectedProductPlan = ref(null)
const productPlanCount = ref(null)
const liveTaskRef = ref(null)
const recoverableTaskRef = ref(null)
const productTaskRef = ref(null)
const productPanelRef = ref(null)
const liveTaskItems = ref([])
const productTaskItems = ref([])
const livePlan = ref(null)
let livePlanTimer = null
const boardsVersion = ref(0)
const boostInitialTargetType = ref('video')
const boostInitialMaterials = ref([])
const quickProductBoost = ref(false)
// 账户级指标行：与经营分析账户列表同源（/dashboard/overview，直播视图 · 今天）
const accountOverview = ref(null)
const accountOverviewLoading = ref(false)
// 本场汇总：直接取直播盯盘同一条大屏数据（同一开播判定），不另算一套
const sessionRoom = ref(null)
// 在播账户集合：与计划头同一份状态事件判定，供店铺下拉头像红圈呼吸
const liveAccountIds = ref([])
const liveAccountIdSet = computed(() => new Set(liveAccountIds.value.map(String)))
const isAccountLive = (account) =>
  liveAccountIdSet.value.has(String(account?.advertiserId || ''))
const accountMaterialVisible = ref(false)
const accountMaterialAccount = ref(null)
// 一键调速：状态按账户缓存，供直播主计划行展示加号 / 暂停按钮
const speedVisible = ref(false)
const speedStates = ref({})
const speedState = ref({})

const actionType = ref('budget')
const actionValue = ref('')

const currentAccount = computed(() => accountStore.currentAccount)
// 下拉只展示各店铺：非授权账户（含历史遗留的 all）一律显示为空，由默认逻辑落到开间KEIGAN旗舰店
const selectedBatchAccountId = computed(() => {
  const accountId = accountStore.currentAccountId
  return accountStore.authorizedAccounts.some((item) => item.advertiserId === accountId) ? accountId : ''
})
const livePlanId = computed(
  () => sessionRoom.value?.planId || livePlan.value?.plan?.planId || currentAccount.value?.deliveryPlanId || '',
)
// 只有一条数据行：当前店铺；overview 未取到时用账户基础信息兜底，保证表头结构不变
const accountTableRows = computed(() => {
  const base = currentAccount.value
  if (!base) return []
  const session = sessionRoom.value || {}
  const plan = livePlan.value?.plan || {}
  const metrics = {
    livePlanId: livePlanId.value,
    // 是否在播：以计划头同一份在播判定为准，账户头像红圈与计划状态同轮变化
    isLive: Boolean(livePlan.value?.live?.isLive),
    // 表内预算/ROI 以计划接口为准，编辑成功后立即反映，不用等账户同步
    dailyBudget: plan.budget ?? base.deliveryPlanBudget,
    roiTarget: plan.roiGoal ?? base.deliveryPlanRoiGoal,
    roomAvatar: base.deliveryAnchorAvatar || session.roomAvatar || '',
    sessionCost: session.sessionCost ?? null,
    sessionGmv: session.sessionGmv ?? null,
    sessionPayOrderCount: session.sessionPayOrderCount ?? null,
    sessionRoi: session.sessionRoi ?? null,
    sessionRefundRate: session.sessionRefundRate ?? null,
    sessionMissing: session.missing || {},
  }
  if (accountOverview.value) return [{ ...accountOverview.value, ...metrics }]
  return [
    {
      name: base.name,
      advertiserId: base.advertiserId,
      deliveryStatus: base.deliveryStatus,
      deliveryStatusLabel: base.deliveryStatusLabel,
      deliveryStatusDisplay: base.deliveryStatusDisplay,
      dataState: 'no_data',
      dataStateLabel: '无数据',
      balance: null,
      dailyBudget: base.deliveryPlanBudget,
      roiTarget: base.deliveryPlanRoiGoal,
      cost: null,
      revenue: null,
      orderCount: null,
      ...metrics,
    },
  ]
})
const accountOverviewRow = computed(() => accountTableRows.value[0] || null)
// 日预算预警：与直播盯盘同一份判定（当日消耗 ÷ 直播计划日预算 ≥ 90%），批量侧附带当前使用率
const budgetWarningMessage = computed(() =>
  isBudgetWarning(accountOverviewRow.value)
    ? budgetWarningText(
        accountOverviewRow.value?.name || currentAccount.value?.name,
        budgetUsageOf(accountOverviewRow.value),
        true,
      )
    : '',
)
// 余额预警：阈值按店铺配置，复用账户列表已加载的余额；
// 文案按抖音号昵称合并成一行，取不到昵称时回退账户名
const balanceWarning = computed(() => balanceWarningSummaryOf(accountStore.accounts))
// 本场块与计划头共用同一份在播判定：状态一变，头像与本场数据同轮更新
const showSessionStats = computed(() => Boolean(livePlan.value?.live?.isLive))
// 预算/ROI 的编辑约束由后端接口下发，前端不硬编码范围
const planEditMeta = computed(() => livePlan.value?.editable || {})
const liveRoomMaterialId = computed(() => livePlan.value?.room?.roomMaterialId || '')
const liveRoomAvatar = computed(
  () => (livePlan.value?.room?.avatar || [])[0] || currentAccount.value?.deliveryAnchorAvatar || '',
)
const liveRoomAnchorName = computed(
  () => livePlan.value?.room?.anchorName || currentAccount.value?.deliveryAnchorName || '',
)
const canOperate = computed(
  () => currentAccount.value?.authStatus === 'authorized',
)
const currentAction = computed(
  () => ACTION_OPTIONS.find((item) => item.value === actionType.value) || ACTION_OPTIONS[0],
)
const actionLabel = computed(() => {
  if (actionType.value === 'budget') return '预算'
  if (actionType.value === 'bid') return '出价'
  if (actionType.value === 'roi_goal') return 'ROI目标'
  return '状态'
})

const openBoost = (controlType, options = {}) => {
  boostControlType.value = controlType
  boostInitialTargetType.value = options.targetType || 'video'
  boostInitialMaterials.value = options.materials || []
  quickProductBoost.value = Boolean(options.quickProduct)
  if (controlType === 'live_boost') {
    boostPlanId.value = livePlanId.value
    boostPlanName.value = livePlan.value?.plan?.name || currentAccount.value?.deliveryPlanName || ''
  } else {
    boostPlanId.value = selectedProductPlan.value?.planId || ''
    boostPlanName.value = selectedProductPlan.value?.name || ''
  }
  boostVisible.value = true
}

const handleBoostScreen = () => openBoost('live_boost', { targetType: 'live_screen' })
const handleBoostMaterial = (material) =>
  openBoost('live_boost', {
    materials: material?.materialId
      ? [{ materialId: String(material.materialId), name: material.name || '' }]
      : [],
  })
// 多选批量追投：一次把选中的视频素材全部带入同一个追投任务（≤20，由弹窗校验）
const handleBoostMaterials = ({ materialIds, materials }) =>
  openBoost('live_boost', {
    materials: materials?.length
      ? materials.map((item) => ({ materialId: String(item.materialId), name: item.name || '' }))
      : (materialIds || []).map((id) => ({ materialId: String(id), name: '' })),
  })

const loadLivePlan = async (refresh = false) => {
  const advertiserId = currentAccount.value?.advertiserId
  if (!advertiserId) {
    livePlan.value = null
    return
  }
  try {
    livePlan.value = await fetchLivePlan({ advertiserId, ...(refresh ? { refresh: true } : {}) })
  } catch (error) {
    // 计划/画面素材取不到时保持为空，追投按钮会按 roomMaterialId 缺失自动禁用
    livePlan.value = null
  }
}

// 一键调速状态：起量读平台、控量读本地记账；以账户为 key 供表格行展示
const loadSpeedState = async () => {
  const advertiserId = currentAccount.value?.advertiserId
  if (!advertiserId || !canOperate.value) {
    speedStates.value = {}
    return
  }
  try {
    const data = await fetchLiveSpeedState({ advertiserId, planId: livePlanId.value || '' })
    speedStates.value = { ...speedStates.value, [advertiserId]: data }
  } catch (error) {
    // 状态取不到时按钮仍可点，最终以提交时的平台校验为准
  }
}

const handleOpenSpeed = async (row) => {
  const advertiserId = row?.advertiserId || currentAccount.value?.advertiserId
  if (!advertiserId) return
  try {
    const data = await fetchLiveSpeedState({
      advertiserId,
      planId: row?.livePlanId || livePlanId.value || '',
    })
    speedStates.value = { ...speedStates.value, [advertiserId]: data }
    speedState.value = data
  } catch (error) {
    speedState.value = speedStates.value[advertiserId] || {}
  }
  speedVisible.value = true
}

// 暂停该计划正在进行的一键控量；平台暂停接口不限控量发起方，本地记录只是辅助状态
const handleStopSpeed = async (row) => {
  const advertiserId = row?.advertiserId || currentAccount.value?.advertiserId
  const planId = row?.livePlanId || livePlanId.value
  if (!advertiserId || !planId) return
  try {
    await ElMessageBox.confirm(
      '将暂停该计划正在进行的一键控量（控量时长固定 0.5 小时，暂停即结束本次控量）。',
      '暂停确认',
      { type: 'warning', confirmButtonText: '确认暂停', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    const result = await stopSmartControl({ advertiserId, planId })
    // 先本地置为已停止，避免等待状态接口时按钮还停留在「正在一键控量」
    const cached = speedStates.value[advertiserId]
    if (cached?.control) {
      speedStates.value = {
        ...speedStates.value,
        [advertiserId]: { ...cached, control: { running: false, source: 'local' } },
      }
    }
    if (result?.clearedOnly) {
      ElMessage.warning(
        `平台未返回可暂停的控量任务，已清除本地控量标记${result.platformMessage ? `（平台：${result.platformMessage}）` : ''}`,
      )
    } else {
      ElMessage.success(`已暂停一键控量（平台 code=${result?.platformCode ?? 0}）`)
    }
    await loadSpeedState()
  } catch (error) {
    const detail = error?.response?.data?.detail
    const message = typeof detail === 'string' ? detail : detail?.message
    const platformMessage = typeof detail === 'object' ? detail?.platformMessage : ''
    ElMessage.error(
      `${message || '暂停失败'}${platformMessage && platformMessage !== message ? `（平台：${platformMessage}）` : ''}`,
    )
    await loadSpeedState()
  }
}

// 起量以平台真实状态为准：结束进行中的 SMART_BOOST 任务
const handleEndSpeed = async (row) => {
  const advertiserId = row?.advertiserId || currentAccount.value?.advertiserId
  const planId = row?.livePlanId || livePlanId.value
  const state = speedStates.value[advertiserId] || {}
  const taskId = state.boost?.taskId
  if (!advertiserId || !planId) return
  try {
    await ElMessageBox.confirm(
      `将结束该计划进行中的一键起量任务${taskId ? `（任务 ${taskId}）` : ''}，结束后不可恢复。`,
      '结束确认',
      { type: 'warning', confirmButtonText: '确认结束', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    const result = await endSmartBoost({ advertiserId, planId })
    if (state.boost) {
      speedStates.value = {
        ...speedStates.value,
        [advertiserId]: { ...state, boost: { running: false, source: 'platform' } },
      }
    }
    ElMessage.success(`已结束一键起量（平台 code=${result?.platformCode ?? 0}）`)
    await loadSpeedState()
    // 强制刷新，绕过后端任务快照缓存，结束后的任务立即从列表移除
    liveTaskRef.value?.reload(true)
    boardsVersion.value += 1
  } catch (error) {
    const detail = error?.response?.data?.detail
    const message = typeof detail === 'string' ? detail : detail?.message
    const platformMessage = typeof detail === 'object' ? detail?.platformMessage : ''
    ElMessage.error(
      `${message || '结束失败'}${platformMessage && platformMessage !== message ? `（平台：${platformMessage}）` : ''}`,
    )
    await loadSpeedState()
  }
}

const handleSpeedDone = async (result) => {
  // 创建成功后先本地回填，保证加号立即切换为「正在一键控量」
  const advertiserId = currentAccount.value?.advertiserId
  if (advertiserId && result?.kind === 'control') {
    const cached = speedStates.value[advertiserId] || {}
    speedStates.value = {
      ...speedStates.value,
      [advertiserId]: {
        ...cached,
        planId: result.planId || cached.planId || '',
        control: {
          running: true,
          budget: result.budget,
          durationHours: result.durationHours,
          expiresAt: result.expiresAt,
          remainingSeconds: 1800,
          source: 'local',
        },
      },
    }
  }
  if (advertiserId && result?.kind === 'boost') {
    const cached = speedStates.value[advertiserId] || {}
    speedStates.value = {
      ...speedStates.value,
      [advertiserId]: {
        ...cached,
        planId: result.planId || cached.planId || '',
        boost: {
          running: true,
          taskId: result.taskId || '',
          status: 'PROCESSING',
          statusLabel: '调控中',
          budget: result.budget,
          durationHours: result.durationHours,
          source: 'local',
        },
      },
    }
  }
  await loadSpeedState()
  await loadLivePlan()
  // 强制刷新，绕过后端任务快照缓存，新建的起量任务立即出现在「调控中任务」
  liveTaskRef.value?.reload(true)
  boardsVersion.value += 1
}

// 行内修改日预算 / ROI 目标：二次确认在表格单元格内完成，这里负责提交与刷新。
// 平台报错原样展示（detail.message + platformMessage），不包装成固定话术。
const handlePlanFieldEdit = async ({ field, value }) => {
  const advertiserId = currentAccount.value?.advertiserId
  const planId = livePlanId.value
  if (!advertiserId || !planId) {
    ElMessage.warning('当前账户没有在投直播主计划，无法修改')
    return
  }
  try {
    const result = await updateLivePlan({
      advertiserId,
      planId,
      field,
      value,
      confirmed: true,
    })
    ElMessage.success(
      `${field === 'budget' ? '日预算' : 'ROI 目标'}已更新：${result?.before ?? '—'} → ${result?.after ?? value}`,
    )
    // 直接回填计划头，避免再次拉计划列表（平台列表接口限流很紧）
    if (livePlan.value?.plan) {
      livePlan.value = {
        ...livePlan.value,
        plan: {
          ...livePlan.value.plan,
          ...(field === 'budget'
            ? { budget: result?.after ?? value }
            : { roiGoal: result?.after ?? value }),
        },
      }
    }
    await loadAccountOverview()
  } catch (error) {
    const detail = error?.response?.data?.detail
    const message = typeof detail === 'string' ? detail : detail?.message
    const platform = typeof detail === 'object' ? detail?.platformMessage : ''
    if (platform && platform !== message) {
      ElMessage.error(`${message || '提交失败'}（平台：${platform}）`)
    } else {
      ElMessage.error(message || platform || '提交失败，请查看后端日志')
    }
  }
}

// 账户列表行与经营分析完全同源：同一接口、同一参数（直播视图 · 今天 · 当前店铺）
const loadAccountOverview = async () => {
  const advertiserId = currentAccount.value?.advertiserId
  if (!advertiserId || !canOperate.value) {
    accountOverview.value = null
    return
  }
  accountOverviewLoading.value = true
  try {
    const data = await fetchOverview(
      { advertiserIds: advertiserId, promotionScope: 'live', period: 'today' },
      { silent: true },
    )
    const accounts = data.accounts || []
    accountOverview.value =
      accounts.find((item) => item.advertiserId === advertiserId) || accounts[0] || null
  } catch (error) {
    accountOverview.value = null
  } finally {
    accountOverviewLoading.value = false
  }
}

// 本场汇总直接复用直播盯盘的大屏数据：同一开播判定、同一账户级直播乘方汇总。
// 未在播 / 本场汇总取不到时 room 为空，四列显示 —，绝不回退日累计。
const loadSessionRoom = async () => {
  const advertiserId = currentAccount.value?.advertiserId
  if (!advertiserId || !canOperate.value) {
    sessionRoom.value = null
    return
  }
  try {
    const data = await fetchLiveBoard({ advertiser_ids: advertiserId }, { silent: true })
    const rooms = data.rooms || []
    sessionRoom.value = rooms.find((item) => item.advertiserId === advertiserId) || null
  } catch (error) {
    sessionRoom.value = null
  }
}

// 在播账户集合：与计划头同源（状态事件），店铺下拉头像据此显示红圈呼吸
const loadLiveAccountStatus = async () => {
  try {
    const data = await fetchLiveBoardStatus({ silent: true })
    liveAccountIds.value = (data?.liveAdvertiserIds || []).map(String)
  } catch (error) {
    // 静默失败：保留上一轮在播提醒，等下一轮同步
  }
}

// 与直播大屏一致：只有 DELIVERY_OK（直播中/投放中）的账户才有素材排行
const openAccountMaterials = (row) => {
  if (!row || row.deliveryStatus !== 'DELIVERY_OK') return
  accountMaterialAccount.value = row
  accountMaterialVisible.value = true
}

// 店铺头像（仅在播时是按钮）→ 直播大屏，并带上对应直播间
const handleRoomJump = (row) => {
  if (!row?.isLive) return
  router.push({ name: 'live', query: { advertiserId: row.advertiserId } })
}

const selectProductPlan = (row) => {
  selectedProductPlan.value = row
  productTaskItems.value = []
  actionType.value = 'budget'
  actionValue.value = ''
  job.value = null
}

// 计划视图的「编辑」：把新表行带入右栏，roiGoal 统一成右栏使用的 roi 字段
const handleProductPlanEdit = (row) => {
  selectProductPlan({ ...row, roi: row.roiGoal })
}

const handleProductOneclick = (row) => {
  selectProductPlan({ ...row, roi: row.roiGoal })
  // 与素材追投共用「新建调控任务」弹窗：工具卡片可互相切换
  openBoost('product_oneclick', { quickProduct: true })
}

const handleProductBoost = (row) => {
  selectProductPlan({ ...row, roi: row.roiGoal })
  openBoost('product_boost', { quickProduct: true })
}

const handleProductPlansLoaded = (data) => {
  productPlanCount.value = data.total || 0
}

// 已在「调控中」任务里的素材，用于在追投弹窗里标记「追投中」
const activeMaterialIds = computed(() => {
  const rows = boostControlType.value === 'live_boost' ? liveTaskItems.value : productTaskItems.value
  const ids = new Set()
  rows.forEach((item) => {
    if (!item.active) return
    ;(item.materialIds || []).forEach((id) => ids.add(String(id)))
  })
  return [...ids]
})

// 素材表「查看详情」：切到调控中任务切片，并定位到包含该素材的任务行
const handleLocateTask = async ({ taskIds }) => {
  if (!taskIds?.length) return
  liveSlice.value = 'tasks'
  await nextTick()
  liveTaskRef.value?.focusTask({ taskIds })
}

// 可恢复任务恢复/删除成功后：刷新调控中任务列表（本池由组件自身重新拉取）
const handleTaskRestored = () => {
  liveTaskRef.value?.reload()
}

const handleBoostExecuted = (job) => {
  loadHistory()
  loadLivePlan()
  loadAccountOverview()
  loadSessionRoom()
  liveTaskRef.value?.reload()
  productTaskRef.value?.reload()
  productPanelRef.value?.reloadPlans(true)
  boardsVersion.value += 1
  // 直接打开批次明细，能看到每条真实调控任务 ID 与耗时
  if (job?.jobNo) openJob(job.jobNo)
}

const handleActionChange = () => {
  actionValue.value = actionType.value === 'status' ? 'enable' : ''
}

const payload = () => ({
  advertiserId: currentAccount.value.advertiserId,
  planIds: selectedProductPlan.value ? [selectedProductPlan.value.planId] : [],
  actionType: actionType.value,
  value: actionValue.value,
})

const handlePreview = async () => {
  if (!selectedProductPlan.value) return ElMessage.warning('请先选择商品计划')
  if (!actionValue.value) return ElMessage.warning(`请填写目标${actionLabel.value}`)
  await loadPreview(payload())
}

const handleConfirm = async ({ autoRollback }) => {
  await confirmExecute({ ...payload(), autoRollback })
  loadHistory()
  // 写成功后即时刷新计划行，并跳过 60s 读缓存
  productPanelRef.value?.reloadPlans(true)
  productTaskRef.value?.reload()
}

const loadHistory = async () => {
  const data = await fetchJobs({ page: 1, pageSize: 10 })
  history.value = data.items || []
}

const accountName = (advertiserId) =>
  accountStore.accounts.find((item) => item.advertiserId === advertiserId)?.name || advertiserId

// 批次结果状态灯：与批量表、任务表、直播卡同一套语义映射
const TONE_BY_TYPE = { success: 'ok', warning: 'warn', danger: 'crit', info: 'off' }
const toneOf = (type) => TONE_BY_TYPE[type] || 'off'

watch(
  () => job.value?.status,
  (status) => {
    if (status && !['pending', 'running'].includes(status)) loadHistory()
  },
)

// 监听「解析后的账户」而不是 currentAccountId：直接带 ?advertiserId= 打开页面时，
// id 在账户列表返回前就已写入，只监听 id 会漏掉首次加载，导致账户概览（含日预算预警）不请求
watch(
  () => accountStore.currentAccount?.advertiserId,
  () => {
    selectedProductPlan.value = null
    productPlanCount.value = null
    productTaskItems.value = []
    liveTaskItems.value = []
    boostVisible.value = false
    job.value = null
    livePlan.value = null
    sessionRoom.value = null
    speedState.value = {}
    loadLivePlan()
    loadAccountOverview()
    loadSessionRoom()
    loadSpeedState()
  },
)

onMounted(() => {
  // 系统开关只影响文案与沙箱标记，不等它返回再发页面数据请求，
  // 否则第一次进页要排队等一个请求才开跑，整页空白时间被拉长
  fetchSystemMeta()
    .then((data) => (systemMeta.value = data))
    .catch(() => {})
  loadHistory()
  loadLivePlan()
  loadAccountOverview()
  loadSessionRoom()
  loadLiveAccountStatus()
  loadSpeedState()
  // 状态探测间隔 60 秒：计划头、本场数据、在播头像在同一轮刷新
  livePlanTimer = setInterval(() => {
    loadLivePlan()
    loadSessionRoom()
    loadLiveAccountStatus()
    loadSpeedState()
  }, 60000)
})

onUnmounted(() => {
  if (livePlanTimer) {
    clearInterval(livePlanTimer)
    livePlanTimer = null
  }
})
</script>

<style scoped>
.batch__account-option {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.batch__account-option-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 店铺下拉：在播账户头像加同款红圈呼吸 + 角标 */
.batch__account-avatar {
  position: relative;
  display: inline-flex;
  flex: 0 0 auto;
  line-height: 0;
  border-radius: 10px;
}

.batch__account-avatar.is-live::after {
  content: '';
  position: absolute;
  inset: -3px;
  border-radius: 12px;
  border: 2px solid #f04438;
  pointer-events: none;
  animation: batch-avatar-breathe 1.8s ease-in-out infinite;
}

.batch__account-live-dot {
  position: absolute;
  right: -3px;
  bottom: -3px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #f04438;
  border: 2px solid #fff;
  box-shadow: 0 0 0 1px rgba(240, 68, 56, 0.35);
  pointer-events: none;
}

@keyframes batch-avatar-breathe {
  0%,
  100% {
    opacity: 1;
    box-shadow: 0 0 0 0 rgba(240, 68, 56, 0.32);
  }
  50% {
    opacity: 0.55;
    box-shadow: 0 0 0 5px rgba(240, 68, 56, 0);
  }
}
/* 账户行整体压紧：缩小面板内边距，配合 AccountTable 的 compact 变体 */
.batch__account-body {
  padding: 8px 6px 12px;
}

.batch__account {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 16px;
  padding: 12px 16px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-inset);
}

.batch__account-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-ink-1);
}

/* 日预算 / 余额预警：红字紧跟店铺选择器右侧，多家分行不挤在一行 */
.batch__budget-alert {
  font-size: 13px;
  font-weight: 600;
  color: var(--qc-danger, #f04438);
}

/* 余额预警：红字 + 前置红灯，呼吸式渐显渐隐，不跳变 */
.batch__balance-alert {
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

.batch__balance-alert::before {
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

.batch__gate {
  margin-bottom: 16px;
}

.batch__tabs {
  margin-bottom: 4px;
}

.batch__hint {
  margin: 12px 0;
}

/* 切片行：浅底容器内从左到右排列，选中项白底墨字 + 细边 */
.batch__slices {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  margin: 14px 0;
  padding: 4px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-inset);
}

.batch__slice {
  flex: 0 0 auto;
  min-width: 0;
  padding: 7px 18px;
  border: 1px solid transparent;
  border-radius: var(--qc-radius-sm);
  background: transparent;
  color: var(--qc-ink-2);
  font-size: 13px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}

.batch__slice:hover {
  background: var(--qc-card);
  color: var(--qc-ink);
}

.batch__slice.is-active {
  border-color: var(--qc-ink-3);
  background: var(--qc-card);
  color: var(--qc-ink);
  font-weight: 700;
  box-shadow: none;
}

.batch__layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 16px;
  margin-bottom: 16px;
}

.batch__plans {
  overflow: hidden;
  padding-bottom: 8px;
}

.batch__plans :deep(.plan-table) {
  padding: 0 16px;
}

.batch__note {
  padding: 0 16px 10px;
  margin: 8px 0 0;
  font-size: 11.5px;
  line-height: 1.6;
}

.batch__config :deep(.el-radio-group) {
  display: grid;
  grid-template-columns: 1fr;
  gap: 6px;
  width: 100%;
}

.batch__config :deep(.el-radio-button__inner) {
  width: 100%;
  border-radius: var(--qc-radius-sm);
  border-left: 1px solid var(--el-border-color);
}

.batch__plan-card {
  padding: 10px 12px;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-inset);
  margin-bottom: 12px;
}

.batch__plan-name {
  font-weight: 600;
  margin-bottom: 2px;
}

.batch__plan-meta {
  display: flex;
  gap: 14px;
  margin-top: 6px;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.batch__ops {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.batch__ops .el-button + .el-button {
  margin-left: 0;
}

.batch__submit {
  width: 100%;
  height: 40px;
  margin-top: 4px;
}

.batch__rules {
  list-style: none;
  padding: 0 10px;
  margin: 0 0 14px;
  display: grid;
  gap: 6px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
  line-height: 1.5;
}

.batch__rules li::before {
  content: '·';
  margin-right: 6px;
  color: var(--qc-primary);
}

/* 直播追投说明紧跟「最近批次」标题，与上方切片内容留出间距、不再悬空 */
.batch__rules--intro {
  margin: 4px 0 6px;
  padding: 0 4px;
}

.batch__job {
  margin-bottom: 16px;
}

.batch__tasks {
  margin-bottom: 16px;
}

.batch__auto {
  margin-bottom: 16px;
}

.batch__tasks .panel__body {
  padding: 0 16px 12px;
}

@media (max-width: 1100px) {
  .batch__layout {
    grid-template-columns: 1fr;
  }
}
</style>
