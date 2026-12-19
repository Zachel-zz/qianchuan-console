<template>
  <div class="shell">
    <aside class="shell__side">
      <div class="brand">
        <div class="brand__mark">Q</div>
        <div>
          <div class="brand__name">千川盯盘台</div>
          <div class="brand__sub">MULTI-ACCOUNT OPS</div>
        </div>
      </div>

      <nav class="nav">
        <router-link
          v-for="item in menus"
          :key="item.name"
          :to="{ name: item.name }"
          class="nav__item"
          :class="{
            'nav__item--active': route.name === item.name,
            'nav__item--live': item.name === 'live' && liveCount > 0,
            'nav__item--balance-warn':
              item.name === 'live' && Boolean(balanceWarning),
          }"
        >
          <el-icon><component :is="item.icon" /></el-icon>
          <span class="nav__text">
            <span class="nav__title">{{ item.title }}</span>
            <span v-if="item.name === 'live' && liveCount > 0" class="nav__live">
              正在直播 {{ liveCount }} 个
            </span>
          </span>
        </router-link>
      </nav>

      <div class="side-note">
        <p class="side-note__title">口径说明</p>
        <p class="side-note__text">ROI 统一按千川广告归因口径，不与抖店全店口径混算。</p>
      </div>
    </aside>

    <section class="shell__main">
      <header class="topbar">
        <div class="topbar__left">
          <!-- 直播间盯盘 / 批量调控：账户维度的筛选不参与本页口径，原位置改为分组名大标题 -->
          <span v-if="isGroupHeaderPage" class="topbar__group">一新电商</span>
          <template v-else>
            <el-select
              :model-value="accountStore.currentAccountId"
              class="account-select"
              filterable
              @update:model-value="handleAccountChange"
            >
              <template #prefix><el-icon><Grid /></el-icon></template>
              <el-option label="全部账户汇总" value="all">
                <span>全部账户汇总</span>
                <span class="option-hint">{{ accountStore.authorizedAccounts.length }} 个可用</span>
              </el-option>
              <el-option
                v-for="item in accountStore.accounts"
                :key="item.advertiserId"
                :label="item.name"
                :value="item.advertiserId"
                :disabled="item.authStatus === 'pending'"
              >
                <span>{{ item.name }}</span>
                <span v-if="item.authStatus === 'pending'" class="option-hint option-hint--danger">
                  无权限
                </span>
              </el-option>
            </el-select>
            <span v-if="accountStore.currentAccount?.authStatus === 'pending'" class="pending-tip">
              该账户无接口权限，仅展示占位，不参与汇总
            </span>
          </template>
        </div>

        <div class="topbar__right">
          <el-tag v-if="systemMeta.qcGate?.circuitOpen" type="danger" effect="plain" round>
            千川限流熔断中，回源已降速
          </el-tag>
          <el-tag v-if="systemMeta.reportDataPeriod" type="info" effect="plain" round>
            {{ reportDataPeriodLabel }}
          </el-tag>
          <!-- 运维发布检查单四态：字段名与 DATA_SOURCE / EXECUTOR / BOOST_REAL_EXECUTE / AUTO_BOOST_REAL_EXECUTE 同名同义 -->
          <div class="topbar__states" aria-label="运行开关四态" data-testid="qc-switch-states">
            <el-tooltip
              v-for="item in switchStates"
              :key="item.key"
              :content="item.tip"
              placement="bottom"
              :show-after="120"
            >
              <span
                class="state-pill"
                :class="`state-pill--${item.tone}`"
                :data-testid="item.testId"
                :data-state="item.state"
                :data-field="item.field"
                :data-label="item.value"
              >
                <span class="state-pill__label">{{ item.label }}</span>
                <span class="state-pill__value">{{ item.value }}</span>
              </span>
            </el-tooltip>
          </div>
          <el-dropdown trigger="click" @command="handleCommand">
            <div class="user">
              <div class="user__avatar">{{ auth.user?.name?.slice(0, 1) || '?' }}</div>
              <div class="user__meta">
                <span class="user__name">{{ auth.user?.name }}</span>
                <span class="user__role">{{ auth.user?.roleName }}</span>
              </div>
              <el-icon><ArrowDown /></el-icon>
            </div>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="password">修改密码</el-dropdown-item>
                <el-dropdown-item divided command="logout">退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <main class="content" :class="{ 'content--live': route.name === 'live' }">
        <router-view />
      </main>
    </section>

    <el-dialog v-model="passwordVisible" title="修改密码" width="420px">
      <el-form ref="passwordFormRef" :model="passwordForm" :rules="passwordRules" label-width="88px">
        <el-form-item label="原密码" prop="oldPassword">
          <el-input v-model="passwordForm.oldPassword" type="password" show-password />
        </el-form-item>
        <el-form-item label="新密码" prop="newPassword">
          <el-input v-model="passwordForm.newPassword" type="password" show-password />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="passwordVisible = false">取消</el-button>
        <el-button type="primary" :loading="passwordLoading" @click="submitPassword">
          确认修改
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { changePassword } from '@/api/modules/auth'
import { fetchLiveBoardStatus, fetchSystemMeta } from '@/api/modules/ops'
import { useAccountStore } from '@/stores/account'
import { useAuthStore } from '@/stores/auth'
import { PERMISSIONS } from '@/constants'
import { reportDataPeriodLabel as reportDataPeriodLabelOf } from '@/constants/metricMeta'
import { balanceWarningSummaryOf } from '@/utils/balanceWarning'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const accountStore = useAccountStore()

// 余额预警复用账户列表已加载的余额（/advertisers → Advertiser.balance），不额外发请求
const balanceWarning = computed(() => balanceWarningSummaryOf(accountStore.accounts))

// 直播间盯盘 / 批量调控页隐藏全局账户下拉，换成页面分组名
const isGroupHeaderPage = computed(() => ['live', 'batch'].includes(route.name))

const systemMeta = ref({ mockDataSource: false, mockExecutor: false, reportDataPeriod: '' })
// 报表分区标识：只按后端实际 data_period 展示；C-2 未定前不把合并口径写死成默认
const reportDataPeriodLabel = computed(() => reportDataPeriodLabelOf(systemMeta.value.reportDataPeriod))

// 四态只做展示，不推断：后端没下发的字段显示「未知」，绝不默认成「关闭」
const sourceText = (value) => {
  const text = String(value ?? '').toLowerCase()
  if (!text) return { value: '未知', tone: 'unknown', raw: '未下发', state: 'unknown' }
  if (text === 'mock') return { value: '模拟', tone: 'safe', raw: value, state: 'mock' }
  if (text === 'qianchuan' || text === 'real') {
    return { value: '真实', tone: 'real', raw: value, state: 'real' }
  }
  return { value: String(value), tone: 'unknown', raw: value, state: 'unknown' }
}
const flagText = (value, name) => {
  if (value === true) return { value: '开启', tone: 'real', raw: `${name}=true`, state: 'enabled' }
  if (value === false) return { value: '关闭', tone: 'off', raw: `${name}=false`, state: 'disabled' }
  // 字段缺失（undefined / null / 非布尔）只能是「未知」，不回落 false
  return { value: '未知', tone: 'unknown', raw: `${name}=未下发`, state: 'unknown' }
}
const switchStates = computed(() => {
  const meta = systemMeta.value || {}
  const source = sourceText(meta.dataSource)
  const executor = sourceText(meta.executor)
  const boost = flagText(meta.boostRealExecute, 'BOOST_REAL_EXECUTE')
  const autoBoost = flagText(meta.autoBoostRealExecute, 'AUTO_BOOST_REAL_EXECUTE')
  return [
    {
      key: 'dataSource',
      testId: 'qc-state-data-source',
      field: 'DATA_SOURCE',
      label: '数据源',
      value: source.value,
      state: source.state,
      tone: source.tone,
      tip: `DATA_SOURCE=${source.raw}：mock=模拟数据源，qianchuan=真实千川数据源`,
    },
    {
      key: 'executor',
      testId: 'qc-state-executor',
      field: 'EXECUTOR',
      label: '批量执行器',
      value: executor.value,
      state: executor.state,
      tone: executor.tone,
      tip: `EXECUTOR=${executor.raw}：mock=只改本地库，qianchuan=调用真实执行接口`,
    },
    {
      key: 'boostRealExecute',
      testId: 'qc-state-boost-real-execute',
      field: 'BOOST_REAL_EXECUTE',
      label: '调控真实执行',
      value: boost.value,
      state: boost.state,
      tone: boost.tone,
      tip: `${boost.raw}：调控任务是否调用千川真实下单`,
    },
    {
      key: 'autoBoostRealExecute',
      testId: 'qc-state-auto-boost-real-execute',
      field: 'AUTO_BOOST_REAL_EXECUTE',
      label: '自动追投真实执行',
      value: autoBoost.value,
      state: autoBoost.state,
      tone: autoBoost.tone,
      tip:
        autoBoost.state === 'unknown'
          ? 'AUTO_BOOST_REAL_EXECUTE 未下发：按「未知」展示，不推断为关闭'
          : `${autoBoost.raw}：自动追投是否真实建任务（还需调控真实执行同时开启）`,
    },
  ]
})
const passwordVisible = ref(false)
const passwordLoading = ref(false)
const passwordFormRef = ref(null)
const passwordForm = reactive({ oldPassword: '', newPassword: '' })
const passwordRules = {
  oldPassword: [{ required: true, message: '请输入原密码', trigger: 'blur' }],
  newPassword: [{ required: true, min: 6, message: '新密码至少 6 位', trigger: 'blur' }],
}

const allMenus = [
  { name: 'live', title: '直播间盯盘', icon: 'VideoCamera', permission: PERMISSIONS.DASHBOARD_VIEW },
  { name: 'batch', title: '批量调控', icon: 'Operation', permission: PERMISSIONS.BATCH_PREVIEW },
  { name: 'dashboard', title: '经营分析', icon: 'DataLine', permission: PERMISSIONS.DASHBOARD_VIEW },
  { name: 'materials', title: '素材库', icon: 'Film', permission: PERMISSIONS.DASHBOARD_VIEW },
  { name: 'products', title: '商品库', icon: 'Goods', permission: PERMISSIONS.DASHBOARD_VIEW },
  { name: 'audit', title: '操作审计', icon: 'Tickets', permission: PERMISSIONS.AUDIT_VIEW },
  { name: 'users', title: '员工管理', icon: 'User', permission: PERMISSIONS.USER_MANAGE },
]
const menus = allMenus.filter((item) => auth.can(item.permission))

// 导航上的「正在直播 N 个」：只读 /status（库里的状态，不触发上游请求），不参与 60s 探测 / 5 分钟快照
const liveCount = ref(0)
const canSeeLive = auth.can(PERMISSIONS.DASHBOARD_VIEW)
let liveCountTimer = null
// 余额单独分钟级刷新：充值后不必整页重载就能消掉「余额紧张」提醒
const BALANCE_REFRESH_MS = 60 * 1000
let balanceTimer = null

const loadLiveCount = async () => {
  try {
    const data = await fetchLiveBoardStatus({ silent: true })
    liveCount.value = Number(data?.liveCount || 0)
  } catch (error) {
    // 角标只是入口提示，取不到就保留上一次的值，不影响页面本身
  }
}

const handleAccountChange = (value) => {
  accountStore.setAccount(value)
}

const handleCommand = (command) => {
  if (command === 'logout') {
    auth.logout()
    router.replace({ name: 'login' })
    return
  }
  passwordVisible.value = true
}

const submitPassword = async () => {
  await passwordFormRef.value.validate()
  passwordLoading.value = true
  try {
    await changePassword(passwordForm)
    ElMessage.success('密码已更新')
    passwordVisible.value = false
    passwordForm.oldPassword = ''
    passwordForm.newPassword = ''
  } finally {
    passwordLoading.value = false
  }
}

onMounted(async () => {
  // 角标先拉：它同时决定「白色扫光」和「正在直播 N 个」是否出现，
  // 不能排在账户/系统信息请求之后，否则任一请求失败都会让两项一起消失。
  loadLiveCount()
  if (canSeeLive) liveCountTimer = setInterval(loadLiveCount, 60 * 1000)
  await Promise.allSettled([
    accountStore.loadAccounts(),
    fetchSystemMeta().then((data) => (systemMeta.value = data)),
  ])
  // 首屏就用后端 TTL 闸门补一次余额（在播 5 分钟内已同步则不请求千川）
  accountStore.refreshBalances()
  // 余额轮询顺带刷新系统状态，用于展示千川闸门是否熔断（本地接口，无千川请求）
  balanceTimer = setInterval(() => {
    accountStore.refreshBalances()
    fetchSystemMeta()
      .then((data) => (systemMeta.value = data))
      .catch(() => {})
  }, BALANCE_REFRESH_MS)
})

onUnmounted(() => {
  if (liveCountTimer) {
    clearInterval(liveCountTimer)
    liveCountTimer = null
  }
  if (balanceTimer) {
    clearInterval(balanceTimer)
    balanceTimer = null
  }
})
</script>

<style scoped>
.shell {
  display: flex;
  min-height: 100vh;
}

/* 侧栏：浅色纸面 rail，靠字重与选中态的左描边区分层级，不用深底与渐变 */
.shell__side {
  width: 198px;
  flex-shrink: 0;
  background: #eef1f2;
  border-right: 1px solid var(--qc-line);
  color: var(--qc-ink-2);
  display: flex;
  flex-direction: column;
  padding: 18px 0;
  position: sticky;
  top: 0;
  height: 100vh;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 18px 20px;
}

.brand__mark {
  width: 26px;
  height: 26px;
  border: 1px solid var(--qc-ink);
  border-radius: var(--qc-radius-sm);
  background: var(--qc-card);
  color: var(--qc-ink);
  font-size: 12px;
  font-weight: 700;
  display: grid;
  place-items: center;
}

.brand__name {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--qc-ink);
  letter-spacing: 0.02em;
}

.brand__sub {
  font-size: 9px;
  letter-spacing: 0.16em;
  color: var(--qc-ink-3);
  margin-top: 1px;
}

.nav {
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 0 10px;
}

.nav__item {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 7px 9px;
  border: 1px solid transparent;
  border-radius: var(--qc-radius);
  color: var(--qc-ink-2);
  text-decoration: none;
  font-size: 12.5px;
  transition: background 0.14s ease, color 0.14s ease;
}

.nav__item:hover {
  background: #e6eaec;
  color: var(--qc-ink);
}

.nav__item--active {
  background: var(--qc-card);
  border-color: var(--qc-line);
  color: var(--qc-ink);
  font-weight: 700;
  box-shadow: inset 2px 0 0 var(--qc-ink);
}

.nav__text {
  display: flex;
  flex-direction: column;
  line-height: 1.25;
  min-width: 0;
}

.nav__title {
  font-size: 12.5px;
}

.nav__live {
  font-size: 10.5px;
  color: var(--qc-success);
  font-weight: 600;
  margin-top: 1px;
  font-variant-numeric: tabular-nums;
}

.nav__item--active .nav__live {
  color: var(--qc-success);
}

/* 店铺余额紧张：左侧「直播间盯盘」泛红并闪烁，与列表里的预警同一视觉 */
.nav__item--balance-warn {
  background: var(--qc-danger-soft);
  border-color: rgba(179, 38, 30, 0.35);
  color: var(--qc-danger);
  box-shadow: inset 2px 0 0 var(--qc-danger);
  animation: nav-balance-blink 1.6s ease-in-out infinite;
}

.nav__item--balance-warn .nav__live {
  color: var(--qc-danger);
}

@keyframes nav-balance-blink {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.55;
  }
}

/* 有直播时从左到右循环扫过的光效；没在播时这个类不会挂上，按钮与其它菜单项一致 */
.nav__item--live {
  position: relative;
  overflow: hidden;
}

.nav__item--live::after {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  width: 45%;
  background: linear-gradient(
    90deg,
    rgba(23, 65, 94, 0) 0%,
    rgba(23, 65, 94, 0.12) 50%,
    rgba(23, 65, 94, 0) 100%
  );
  transform: translateX(-120%);
  animation: nav-sweep 3.2s ease-in-out infinite;
  pointer-events: none;
}

@keyframes nav-sweep {
  0% {
    transform: translateX(-120%);
  }
  60%,
  100% {
    transform: translateX(260%);
  }
}

.side-note {
  margin-top: auto;
  border-top: 1px solid var(--qc-line);
  padding: 12px 18px 0;
}

.side-note__title {
  margin: 0 0 5px;
  font-size: 10px;
  color: var(--qc-ink-3);
  letter-spacing: 0.12em;
}

.side-note__text {
  margin: 0;
  font-size: 10.5px;
  line-height: 1.65;
  color: var(--qc-ink-3);
}

.shell__main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.topbar {
  height: 58px;
  background: #fff;
  border-bottom: 1px solid var(--qc-line);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  gap: 16px;
  position: sticky;
  top: 0;
  z-index: 20;
}

.topbar__left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.account-select {
  width: 280px;
}

/* 直播间盯盘顶部：原账户下拉位置的分组名大标题 */
.topbar__group {
  font-size: 20px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.02em;
  color: var(--qc-ink);
}

.option-hint {
  float: right;
  margin-left: 12px;
  color: var(--qc-ink-3);
  font-size: 12px;
}

.option-hint--danger {
  color: var(--qc-danger);
}

.pending-tip {
  font-size: 11.5px;
  color: var(--qc-danger);
  background: var(--qc-danger-soft);
  padding: 3px 9px;
  border-radius: var(--qc-radius-sm);
}

.topbar__right {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

/* 四态常驻：每项同时写字段名与取值，避免「以为在真实执行，实际是 mock」 */
.topbar__states {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
}

.state-pill {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 2px 7px;
  border: 1px solid var(--qc-line);
  border-radius: 999px;
  background: var(--qc-inset);
  color: var(--qc-ink-2);
  font-size: 11px;
  line-height: 1.5;
  white-space: nowrap;
  cursor: help;
}

.state-pill__label {
  color: var(--qc-ink-3);
}

.state-pill__value {
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.state-pill--safe {
  background: var(--qc-card);
  border-color: var(--qc-line-strong);
}

.state-pill--off {
  background: var(--qc-inset);
}

.state-pill--real {
  background: var(--qc-danger-soft);
  border-color: rgba(179, 38, 30, 0.35);
  color: var(--qc-danger);
}

.state-pill--real .state-pill__label {
  color: var(--qc-danger);
}

.state-pill--unknown {
  background: var(--qc-warning-soft);
  border-color: rgba(162, 98, 0, 0.35);
  border-style: dashed;
  color: var(--qc-warning);
}

.state-pill--unknown .state-pill__label {
  color: var(--qc-warning);
}

.user {
  display: flex;
  align-items: center;
  gap: 9px;
  cursor: pointer;
  padding: 4px 6px;
  border-radius: var(--qc-radius);
}

.user:hover {
  background: #f2f5f5;
}

.user__avatar {
  width: 27px;
  height: 27px;
  border-radius: 50%;
  background: #e4e9eb;
  color: var(--qc-ink-2);
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
}

.user__meta {
  display: flex;
  flex-direction: column;
  line-height: 1.25;
}

.user__name {
  font-size: 12.5px;
  font-weight: 500;
}

.user__role {
  font-size: 10.5px;
  color: var(--qc-ink-3);
}

.content {
  flex: 1;
}

/* 直播间盯盘与其它页面共用浅色画布；原先的深蓝底只服务于深色大屏，已随设计语言移除 */
.content--live {
  background: var(--qc-bg);
}

@media (max-width: 900px) {
  .shell__side {
    display: none;
  }

  .account-select {
    width: 200px;
  }
}
</style>
