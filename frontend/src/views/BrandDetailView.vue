<template>
  <div class="page">
    <div class="page__head">
      <div class="brand-head">
        <el-button link type="primary" class="brand-head__back" @click="goBack">
          ← 返回品牌列表
        </el-button>
        <h1 class="page__title">
          {{ brand.name || '品牌详情' }}
          <el-tag
            v-if="brand.profileStatus"
            :type="profileMeta(brand.profileStatus).type"
            effect="plain"
            round
            size="small"
          >
            {{ profileMeta(brand.profileStatus).label }}
          </el-tag>
          <el-tag v-if="brand.status" type="info" effect="plain" round size="small">
            {{ brand.status === 'archived' ? '已归档' : '启用中' }}
          </el-tag>
          <el-tag v-if="brand.category" effect="plain" round size="small">
            {{ brand.category }}
          </el-tag>
        </h1>
        <p class="page__subtitle">
          <template v-if="brand.sourceUrl">
            画像来源：<a :href="brand.sourceUrl" target="_blank" rel="noopener noreferrer">飞书文档（需登录）</a>
          </template>
          <template v-else>
            画像来源：<QcUnavailable kind="empty" reason="来源链接未记录" />
          </template>
          · 千川账户按 aweme_id 自动关联，只读展示。
        </p>
      </div>
      <div class="page__actions">
        <el-button
          v-if="canEditProfile"
          size="small"
          :disabled="!detail"
          @click="profileVisible = true"
        >
          编辑画像
        </el-button>
        <el-button
          v-if="canManage"
          size="small"
          type="primary"
          :disabled="!detail"
          @click="editVisible = true"
        >
          编辑基础信息
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="isDemo"
      class="page__alert"
      type="info"
      :closable="false"
      show-icon
      title="示例数据预览（?mock=1）"
      description="当前展示的是前端内置示例数据，仅用于验证页面结构；同步、绑定、解绑等写操作不会在示例模式下伪造成功。"
    />

    <el-alert
      v-if="loadError && detail"
      class="page__alert"
      type="warning"
      :closable="false"
      show-icon
      title="本次刷新失败，页面保留的是上一次成功的数据"
    >
      <template #default>
        <span>{{ loadError }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </template>
    </el-alert>

    <template v-if="detail">
      <section class="panel">
        <div class="panel__head">
          <h2 class="panel__title">品牌基础信息</h2>
          <span class="tag-soft mono">{{ brand.code }}</span>
        </div>
        <div class="panel__body meta-grid">
          <div class="meta-item">
            <span class="meta-item__label">品牌编码</span>
            <span class="mono">{{ brand.code || '— 不可用' }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-item__label">品牌名称</span>
            <span>{{ brand.name || '— 不可用' }}</span>
          </div>
          <div class="meta-item meta-item--wide">
            <span class="meta-item__label">副标题</span>
            <span v-if="brand.subtitle">{{ brand.subtitle }}</span>
            <QcUnavailable v-else kind="empty" reason="画像未导入" />
          </div>
          <div class="meta-item">
            <span class="meta-item__label">品类</span>
            <span v-if="brand.category">{{ brand.category }}</span>
            <QcUnavailable v-else kind="empty" reason="品牌品类未维护" />
          </div>
          <div class="meta-item">
            <span class="meta-item__label">排序</span>
            <span class="mono num">{{ brand.sortOrder ?? 0 }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-item__label">画像更新时间</span>
            <span v-if="brand.profileUpdatedAt" class="mono">{{ formatTime(brand.profileUpdatedAt) }}</span>
            <QcUnavailable v-else kind="empty" reason="画像尚未编辑过" />
          </div>
        </div>
      </section>

      <section class="panel panel--gap">
        <div class="panel__head">
          <h2 class="panel__title">品牌画像（四段）</h2>
          <span class="tag-soft">原文按换行与「- 」要点原样展示</span>
        </div>
        <div class="panel__body profile-grid">
          <article v-for="item in PROFILE_SECTIONS" :key="item.key" class="profile-block">
            <header class="profile-block__head">
              <span class="profile-block__title">{{ segment(item.key)?.title || item.label }}</span>
              <span class="muted profile-block__tag">pre-line</span>
            </header>
            <template v-if="hasContent(item.key)">
              <div
                class="profile-block__text"
                :class="{ 'is-collapsed': collapsed[item.key] }"
              >
                {{ segment(item.key).content }}
              </div>
              <el-button
                v-if="isLong(item.key)"
                link
                type="primary"
                size="small"
                @click="collapsed[item.key] = !collapsed[item.key]"
              >
                {{ collapsed[item.key] ? '展开' : '收起' }}
              </el-button>
            </template>
            <QcUnavailable v-else kind="empty" reason="画像内容未导入" />
          </article>
        </div>
      </section>

      <section class="panel panel--gap">
        <div class="panel__head">
          <h2 class="panel__title">抖音号（{{ awemes.length }} 个）</h2>
          <div v-if="canManage" class="panel__actions">
            <el-button size="small" :loading="syncing" @click="handleSync">同步抖音号</el-button>
            <el-button size="small" type="primary" @click="bindAwemeVisible = true">绑定抖音号</el-button>
          </div>
        </div>
        <div class="panel__body">
          <div v-if="awemes.length" class="aweme-grid">
            <BrandAwemeCard
              v-for="aweme in awemes"
              :key="aweme.awemeId"
              :aweme="aweme"
              :can-manage="canManage"
              @bind-host="openBindHost(aweme)"
              @unbind-host="handleUnbindHost(aweme, $event)"
              @set-primary="handleSetPrimary(aweme, $event)"
              @unbind-aweme="handleUnbindAweme(aweme)"
            />
          </div>
          <el-empty
            v-else
            description="暂无抖音号。点「同步抖音号」从千川账户识别，或绑定已存在的抖音号。"
            :image-size="72"
          />
        </div>
      </section>

      <section class="panel panel--gap">
        <div class="panel__head">
          <h2 class="panel__title">主播（{{ hosts.length }} 人）</h2>
          <div v-if="canManage" class="panel__actions">
            <el-tooltip
              :disabled="awemes.length > 0"
              content="请先在「抖音号」区同步或绑定抖音号"
              placement="top"
            >
              <span>
                <el-button size="small" :disabled="!awemes.length" @click="openBindHost(null)">
                  绑定主播
                </el-button>
              </span>
            </el-tooltip>
          </div>
        </div>
        <div class="panel__body">
          <BrandHostTable
            :hosts="hosts"
            :can-manage="canManage"
            :loading="hostsLoading"
            @set-primary="handleSetPrimaryFromTable"
            @unbind="handleUnbindFromTable"
          />
          <p class="host-note">
            同一主播可绑定多个抖音号：本表按 host_id 去重，「所属抖音号」列列出全部；解绑只删除绑定关系，
            主播台账、排班与录屏匹配不受影响。
          </p>
        </div>
      </section>
    </template>

    <section v-else-if="!loading" class="panel">
      <el-empty :description="emptyDescription" :image-size="88">
        <el-button size="small" @click="goBack">返回品牌列表</el-button>
        <el-button size="small" type="primary" @click="load">重试</el-button>
      </el-empty>
    </section>

    <BrandProfileDrawer
      v-model="profileVisible"
      :brand="brand"
      @saved="load"
      @reload="load"
    />
    <BrandFormDialog v-model="editVisible" :brand="brand" @saved="load" />
    <BindAwemeDialog
      v-model="bindAwemeVisible"
      :brand-id="brandId"
      :demo="isDemo"
      @saved="load"
    />
    <BindHostDialog
      v-model="bindHostVisible"
      :brand-id="brandId"
      :awemes="awemes"
      :default-aweme-id="bindHostAwemeId"
      :hosts="hostOptions"
      @saved="load"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import {
  brandErrorText,
  brandRequestState,
  fetchBrand,
  fetchLiveHosts,
  syncBrandAwemes,
  unbindAwemeHost,
  unbindBrandAweme,
  updateAwemeHost,
} from '@/api/modules/brand'
import { mockBrandDetail, mockLiveHosts, mockSyncResult } from '@/api/modules/brandMock'
import BindAwemeDialog from '@/components/brand/BindAwemeDialog.vue'
import BindHostDialog from '@/components/brand/BindHostDialog.vue'
import BrandAwemeCard from '@/components/brand/BrandAwemeCard.vue'
import BrandFormDialog from '@/components/brand/BrandFormDialog.vue'
import BrandHostTable from '@/components/brand/BrandHostTable.vue'
import BrandProfileDrawer from '@/components/brand/BrandProfileDrawer.vue'
import QcUnavailable from '@/components/common/QcUnavailable.vue'
import { BRAND_PROFILE_STATUS, PERMISSIONS } from '@/constants'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const canManage = computed(() => auth.can(PERMISSIONS.BRANDS_MANAGE))
const canEditProfile = computed(() => auth.can(PERMISSIONS.BRANDS_PROFILE_EDIT))
const isDemo = computed(() => route.query.mock === '1')
const brandId = computed(() => route.params.brandId)

const PROFILE_SECTIONS = [
  { key: 'audience', label: '基础人群画像' },
  { key: 'positioning', label: '品牌定位' },
  { key: 'tone', label: '品牌调性' },
  { key: 'target_customer', label: '目标客户' },
]

const detail = ref(null)
const loading = ref(false)
const loadState = ref('')
const loadError = ref('')
const collapsed = reactive({
  audience: true,
  positioning: true,
  tone: true,
  target_customer: true,
})

const profileVisible = ref(false)
const editVisible = ref(false)
const bindAwemeVisible = ref(false)
const bindHostVisible = ref(false)
const bindHostAwemeId = ref('')
const hostOptions = ref([])
const hostsLoading = ref(false)
const syncing = ref(false)

const brand = computed(() => detail.value?.brand || {})
const awemes = computed(() => detail.value?.awemes || [])

// 主播按 host_id 去重，所属抖音号全列（同一主播可跨多个抖音号）
const hosts = computed(() => {
  const map = new Map()
  for (const aweme of awemes.value) {
    for (const host of aweme.hosts || []) {
      if (!host.hostId) continue
      let entry = map.get(host.hostId)
      if (!entry) {
        entry = {
          hostId: host.hostId,
          name: host.name || '',
          aliases: host.aliases || [],
          isPrimary: false,
          active: false,
          awemes: [],
        }
        map.set(host.hostId, entry)
      }
      if (!entry.name && host.name) entry.name = host.name
      if (!entry.aliases.length && (host.aliases || []).length) entry.aliases = host.aliases
      entry.active = entry.active || (host.enabled !== false && host.status !== 'ended')
      entry.isPrimary = entry.isPrimary || Boolean(host.isPrimary)
      entry.awemes.push({
        id: aweme.awemeId,
        name: aweme.nickname || aweme.awemeId,
        isPrimary: Boolean(host.isPrimary),
      })
    }
  }
  return [...map.values()].map((entry) => ({
    ...entry,
    enabled: entry.active,
    status: entry.active ? 'active' : 'ended',
  }))
})

const profileMeta = (status) => BRAND_PROFILE_STATUS[status] || BRAND_PROFILE_STATUS.empty
const segment = (key) => brand.value.profile?.[key] || null
const hasContent = (key) => Boolean(segment(key)?.content?.trim())
const isLong = (key) => {
  const content = segment(key)?.content || ''
  return content.split('\n').length > 6 || content.length > 240
}
const formatTime = (value) => (value ? String(value).replace('T', ' ').slice(0, 16) : '—')

const emptyDescription = computed(() => {
  if (loadState.value === 'notReady') return '品牌接口未就绪（HTTP 404）'
  if (loadState.value === 'forbidden') return '当前账号没有品牌查看权限'
  if (loadError.value) return `加载失败：${loadError.value}`
  return '品牌不存在或已归档'
})

const goBack = () => {
  router.push({ name: 'brands', query: isDemo.value ? { mock: '1' } : {} })
}

const load = async () => {
  loading.value = true
  loadError.value = ''
  try {
    detail.value = isDemo.value ? mockBrandDetail(brandId.value) : await fetchBrand(brandId.value)
    loadState.value = ''
  } catch (error) {
    const state = brandRequestState(error)
    loadState.value = state.kind
    loadError.value = state.text
    // 保留旧数据；无权限与列表页一致走 /403
    if (state.kind === 'forbidden') router.replace({ name: 'forbidden' })
  } finally {
    loading.value = false
  }
}

const handleSync = async () => {
  if (isDemo.value) {
    const result = mockSyncResult()
    ElMessage.success(`${result.message}；示例模式未调用真实同步接口`)
    return
  }
  syncing.value = true
  try {
    const result = await syncBrandAwemes({ brandId: brandId.value })
    const summary = result?.message
      || `同步完成：新增 ${result?.created ?? 0} 个、更新 ${result?.updated ?? 0} 个、跳过 ${result?.skipped ?? 0} 个`
    ElMessage.success(summary)
    await load()
  } catch (error) {
    // 同步失败（404 未就绪 / 超时 / 上游识别失败）都要明确提示，不假装成功
    ElMessage.error(brandErrorText(error))
  } finally {
    syncing.value = false
  }
}

const handleUnbindAweme = async (aweme) => {
  const name = aweme.nickname || `抖音号 ${aweme.awemeId}`
  try {
    await ElMessageBox.confirm(
      `确认解绑「${name}」？解绑后该抖音号及其主播绑定将从本品牌移除；主播台账、排班与录屏匹配不受影响。`,
      '解绑抖音号',
      { type: 'warning', confirmButtonText: '解绑', cancelButtonText: '取消' },
    )
  } catch (error) {
    return
  }
  try {
    await unbindBrandAweme(brandId.value, aweme.awemeId)
    ElMessage.success('抖音号已解绑')
    await load()
  } catch (error) {
    ElMessage.error(brandErrorText(error))
  }
}

const openBindHost = async (aweme) => {
  if (!awemes.value.length) {
    ElMessage.warning('请先在「抖音号」区同步或绑定抖音号')
    return
  }
  bindHostAwemeId.value = aweme?.awemeId || ''
  hostsLoading.value = true
  try {
    if (isDemo.value) {
      hostOptions.value = mockLiveHosts().items
    } else {
      const data = await fetchLiveHosts({ enabled_only: false })
      hostOptions.value = data?.items || []
    }
  } catch (error) {
    // 台账取不到不影响新建主播，弹窗内仍可手工新建
    hostOptions.value = []
    ElMessage.warning(`主播台账加载失败：${brandErrorText(error)}；可新建主播`)
  } finally {
    hostsLoading.value = false
  }
  bindHostVisible.value = true
}

const handleSetPrimary = async (aweme, host) => {
  try {
    await updateAwemeHost(brandId.value, aweme.awemeId, host.hostId, { isPrimary: true })
    ElMessage.success(`已将 ${host.name || host.hostId} 设为主播`)
    await load()
  } catch (error) {
    ElMessage.error(brandErrorText(error))
  }
}

const handleUnbindHost = async (aweme, host) => {
  await confirmUnbindHost(host, { id: aweme.awemeId, name: aweme.nickname || aweme.awemeId })
}

const handleSetPrimaryFromTable = ({ host, aweme }) => handleSetPrimary({ awemeId: aweme.id, nickname: aweme.name }, host)
const handleUnbindFromTable = ({ host, aweme }) => confirmUnbindHost(host, aweme)

const confirmUnbindHost = async (host, aweme) => {
  try {
    await ElMessageBox.confirm(
      `解绑后 ${host.name || host.hostId} 将不再属于「${aweme.name}」，主播台账、排班与录屏匹配不受影响。确认解绑？`,
      '解绑主播',
      { type: 'warning', confirmButtonText: '解绑', cancelButtonText: '取消' },
    )
  } catch (error) {
    return
  }
  try {
    await unbindAwemeHost(brandId.value, aweme.id, host.hostId)
    ElMessage.success('主播已解绑')
    await load()
  } catch (error) {
    ElMessage.error(brandErrorText(error))
  }
}

onMounted(load)
</script>

<style scoped>
.page__actions {
  display: flex;
  gap: 8px;
}

.page__alert {
  margin-bottom: 12px;
}

.brand-head__back {
  margin: 0 0 6px;
  font-size: 12px;
}

.panel--gap {
  margin-top: 12px;
}

.panel__actions {
  display: flex;
  gap: 8px;
}

.meta-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px 18px;
}

.meta-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.meta-item--wide {
  grid-column: span 2;
}

.meta-item__label {
  font-size: 11px;
  letter-spacing: 0.05em;
  color: var(--qc-ink-3);
}

.profile-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.profile-block {
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  padding: 10px 12px 12px;
  min-width: 0;
}

.profile-block__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.profile-block__title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--qc-ink);
}

.profile-block__tag {
  font-size: 10.5px;
  letter-spacing: 0.04em;
}

/* 保留原文换行与「- 」要点；超长默认折叠 6 行，不做二次排版 */
.profile-block__text {
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--qc-ink-2);
  white-space: pre-line;
  word-break: break-word;
}

.profile-block__text.is-collapsed {
  max-height: 10.2em;
  overflow: hidden;
}

.aweme-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(330px, 1fr));
  gap: 12px;
}

.host-note {
  margin: 10px 0 0;
  font-size: 11.5px;
  line-height: 1.65;
  color: var(--qc-ink-3);
}

@media (max-width: 1100px) {
  .meta-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .profile-grid {
    grid-template-columns: 1fr;
  }
}
</style>
