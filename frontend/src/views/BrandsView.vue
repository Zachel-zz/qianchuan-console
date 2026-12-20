<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">品牌管理</h1>
        <p class="page__subtitle">
          品牌基础信息与画像来自《四大服饰品牌详细画像报告》；抖音号在本模块维护绑定关系，主播在「主播信息库」独立维护，不绑定品牌。
          抖音号计数为接口返回的真实值，0 表示确实没有抖音号，不按缺数处理。
        </p>
      </div>
      <div class="page__actions">
        <el-button
          v-if="canManage"
          size="small"
          type="primary"
          @click="openCreate"
        >
          新建品牌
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
      description="当前展示的是前端内置示例数据，仅用于验证页面结构；新增、编辑、归档等写操作仍会调用真实接口并如实报错。"
    />

    <div class="panel brand-filter">
      <div class="brand-filter__body">
        <el-input
          v-model="filters.keyword"
          size="small"
          clearable
          class="brand-filter__search"
          placeholder="搜索品牌名 / 编码 / 抖音号 / 千川账户"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="filters.category" size="small" clearable placeholder="品类" class="brand-filter__select">
          <el-option
            v-for="item in BRAND_CATEGORY_OPTIONS"
            :key="item.value"
            :label="item.label"
            :value="item.value"
          />
        </el-select>
        <el-select v-model="filters.profileStatus" size="small" clearable placeholder="画像状态" class="brand-filter__select">
          <el-option
            v-for="(meta, key) in BRAND_PROFILE_STATUS"
            :key="key"
            :label="meta.label"
            :value="key"
          />
        </el-select>
        <el-select v-model="filters.status" size="small" class="brand-filter__select">
          <el-option label="启用中" value="active" />
          <el-option label="已归档" value="archived" />
          <el-option label="全部状态" value="all" />
        </el-select>
        <el-button size="small" type="primary" @click="search">查询</el-button>
        <el-button size="small" @click="resetFilters">重置</el-button>
      </div>
    </div>

    <el-alert
      v-if="loadError && rows.length"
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

    <section class="panel">
      <div class="panel__head">
        <h2 class="panel__title">{{ loadState ? '品牌列表' : `品牌列表（${total}）` }}</h2>
        <span class="tag-soft">按 sortOrder 升序</span>
      </div>
      <div v-loading="loading" class="brand-grid">
        <article
          v-for="row in rows"
          :key="row.id"
          class="brand-card"
          tabindex="0"
          @click="openDetail(row)"
          @keyup.enter="openDetail(row)"
        >
          <header class="brand-card__head">
            <img
              v-if="cardAvatar(row)"
              :src="cardAvatar(row)"
              class="brand-card__avatar"
              alt=""
            />
            <span v-else class="brand-card__avatar brand-card__avatar--text">
              {{ initialOf(row.name) }}
            </span>
            <div class="brand-card__ident">
              <span class="brand-card__name">{{ row.name || '— 不可用' }}</span>
              <span class="mono muted">{{ row.code || '—' }}</span>
            </div>
            <div class="brand-card__actions" @click.stop>
              <el-button v-if="canManage" link type="primary" size="small" @click="openEdit(row)">
                编辑
              </el-button>
              <el-tooltip
                v-if="canManage"
                :disabled="!archiveBlocked(row)"
                :content="`该品牌仍有 ${awemeCountOf(row)} 个抖音号，请先解绑后再归档`"
                placement="top"
              >
                <span>
                  <el-button
                    link
                    type="danger"
                    size="small"
                    :disabled="archiveBlocked(row)"
                    @click="archive(row)"
                  >
                    归档
                  </el-button>
                </span>
              </el-tooltip>
            </div>
          </header>

          <div class="brand-card__body">
            <p v-if="row.subtitle" class="brand-card__subtitle">{{ row.subtitle }}</p>
            <QcUnavailable v-else kind="empty" reason="画像未导入" />

            <div class="brand-card__tags">
              <span v-if="row.category" class="tag-soft">{{ row.category }}</span>
              <QcUnavailable v-else kind="empty" reason="品牌品类未维护" />
              <el-tag
                :type="profileMeta(row.profileStatus).type"
                effect="plain"
                round
                size="small"
              >
                {{ profileMeta(row.profileStatus).label }}
              </el-tag>
            </div>

            <div class="brand-card__stats">
              <div class="brand-card__stat">
                <span class="brand-card__stat-label">抖音号</span>
                <b v-if="awemeCountOf(row) !== null" class="num">{{ awemeCountOf(row) }}</b>
                <QcUnavailable v-else kind="empty" reason="计数未返回" />
              </div>
              <div class="brand-card__stat">
                <span class="brand-card__stat-label">千川账号</span>
                <b v-if="qianchuanCountOf(row) !== null" class="num">{{ qianchuanCountOf(row) }}</b>
                <QcUnavailable v-else kind="empty" reason="计数未返回" />
              </div>
            </div>
          </div>

          <footer class="brand-card__foot">
            <span class="muted">
              #{{ row.sortOrder ?? 0 }} · 更新于 {{ formatTime(row.updatedAt) }}
            </span>
            <span class="brand-card__link">查看详情 →</span>
          </footer>
        </article>
      </div>

      <div v-if="!rows.length && !loading" class="brand-empty">
        <el-empty :description="emptyDescription" :image-size="88">
          <div class="empty-actions">
            <el-button v-if="canManage && loadState !== 'forbidden'" size="small" type="primary" @click="openCreate">
              新建品牌
            </el-button>
            <el-button size="small" @click="load">重试</el-button>
          </div>
          <p v-if="loadState === 'notReady'" class="empty-hint">
            品牌数据由后端 seed 导入，前端不读取 seed、不编造抖音号与千川账户；接口合入后本页自动可用。
          </p>
        </el-empty>
      </div>
      <div v-if="total > pageSize" class="brand-pager">
        <el-pagination
          v-model:current-page="page"
          :page-size="pageSize"
          :total="total"
          layout="total, prev, pager, next"
          small
          @current-change="load"
        />
      </div>
    </section>

    <BrandFormDialog v-model="formVisible" :brand="editingBrand" @saved="load" />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import { archiveBrand, brandErrorText, brandRequestState, fetchBrands } from '@/api/modules/brand'
import { mockBrandList } from '@/api/modules/brandMock'
import BrandFormDialog from '@/components/brand/BrandFormDialog.vue'
import QcUnavailable from '@/components/common/QcUnavailable.vue'
import {
  BRAND_CATEGORY_OPTIONS,
  BRAND_PROFILE_STATUS,
  PERMISSIONS,
} from '@/constants'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const canManage = computed(() => auth.can(PERMISSIONS.BRANDS_MANAGE))
const isDemo = computed(() => route.query.mock === '1')

const filters = reactive({
  keyword: '',
  category: '',
  profileStatus: '',
  status: 'active',
})
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const rows = ref([])
const loading = ref(false)
// '' | notReady | forbidden | timeout | offline | error
const loadState = ref('')
const loadError = ref('')

const formVisible = ref(false)
const editingBrand = ref(null)

const profileMeta = (status) => BRAND_PROFILE_STATUS[status] || BRAND_PROFILE_STATUS.empty
const initialOf = (name) => (name ? String(name).trim().slice(0, 1).toUpperCase() : '—')
// 计数口径：字段缺失返回 null（页面显示「— 不可用」），真实 0 正常显示 0
const firstAweme = (row) => {
  if (Array.isArray(row.awemes) && row.awemes.length) return row.awemes[0]
  return row.firstAweme || null
}
// 卡片头像取该品牌已绑定抖音号的第一个 avatarUrl，没有则首字占位
const cardAvatar = (row) =>
  firstAweme(row)?.avatarUrl || row.awemeAvatar || ''
const awemeCountOf = (row) => {
  const explicit = row.awemeCount ?? row.accountCounts?.aweme
  if (explicit !== undefined && explicit !== null) return Number(explicit)
  if (Array.isArray(row.awemes)) return row.awemes.length
  return null
}
const qianchuanCountOf = (row) => {
  const explicit = row.qianchuanCount ?? row.qianchuanAccountCount ?? row.accountCounts?.qianchuan
  if (explicit !== undefined && explicit !== null) return Number(explicit)
  if (Array.isArray(row.awemes)) {
    return row.awemes.reduce(
      (sum, aweme) => sum + (aweme.advertisers || aweme.qianchuanAccounts || []).length,
      0,
    )
  }
  return null
}
const archiveBlocked = (row) => (awemeCountOf(row) || 0) > 0
const formatTime = (value) => (value ? String(value).replace('T', ' ').slice(0, 16) : '—')

const emptyDescription = computed(() => {
  if (loadState.value === 'notReady') return '品牌接口未就绪（HTTP 404）'
  if (loadState.value === 'forbidden') return '当前账号没有品牌查看权限'
  if (loadError.value) return `加载失败：${loadError.value}`
  return '暂无品牌'
})

const buildParams = () => {
  const params = { page: page.value, pageSize: pageSize.value, status: filters.status }
  if (filters.keyword.trim()) params.keyword = filters.keyword.trim()
  if (filters.category) params.category = filters.category
  if (filters.profileStatus) params.profileStatus = filters.profileStatus
  return params
}

const load = async () => {
  loading.value = true
  loadError.value = ''
  try {
    if (isDemo.value) {
      const data = mockBrandList(buildParams())
      rows.value = data.items || []
      total.value = Number(data.total || 0)
      loadState.value = ''
      return
    }
    const data = await fetchBrands(buildParams())
    rows.value = data?.items || []
    total.value = Number(data?.total ?? rows.value.length)
    loadState.value = ''
  } catch (error) {
    const state = brandRequestState(error)
    loadState.value = state.kind
    loadError.value = state.text
    // 无权限：直链和接口一致走 /403；不清空已有行，避免闪烁成空表
    if (state.kind === 'forbidden') {
      router.replace({ name: 'forbidden' })
    }
  } finally {
    loading.value = false
  }
}

const search = () => {
  page.value = 1
  load()
}

const resetFilters = () => {
  Object.assign(filters, { keyword: '', category: '', profileStatus: '', status: 'active' })
  search()
}

const openCreate = () => {
  editingBrand.value = null
  formVisible.value = true
}

const openEdit = (row) => {
  editingBrand.value = row
  formVisible.value = true
}

const openDetail = (row) => {
  router.push({
    name: 'brand-detail',
    params: { brandId: row.id },
    query: isDemo.value ? { mock: '1' } : {},
  })
}

const archive = async (row) => {
  if (archiveBlocked(row)) {
    ElMessage.warning(`该品牌仍有 ${awemeCountOf(row)} 个抖音号，请先解绑后再归档`)
    return
  }
  try {
    await ElMessageBox.confirm(
      `确认归档「${row.name}」？归档为软删，默认列表不再展示，品牌下的抖音号绑定关系会保留。`,
      '归档品牌',
      { type: 'warning', confirmButtonText: '归档', cancelButtonText: '取消' },
    )
  } catch (error) {
    return
  }
  try {
    await archiveBrand(row.id)
    ElMessage.success('品牌已归档')
    await load()
  } catch (error) {
    ElMessage.error(brandErrorText(error))
  }
}

// 浏览器前进/后退切换 mock 参数时重新取数
watch(
  () => route.query.mock,
  () => load(),
)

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

.brand-filter {
  margin-bottom: 12px;
}

.brand-filter__body {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 10px 12px;
}

.brand-filter__search {
  width: 300px;
}

.brand-filter__select {
  width: 136px;
}

.brand-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 14px;
  padding: 12px;
  min-height: 180px;
}

.brand-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  background: var(--qc-card);
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 3px 10px rgba(16, 24, 40, 0.05);
  cursor: pointer;
  outline: none;
  transition: transform 0.18s ease, box-shadow 0.18s ease, border-color 0.18s ease;
}

.brand-card:hover,
.brand-card:focus-visible {
  transform: translateY(-2px);
  border-color: var(--qc-line-strong);
  box-shadow: 0 4px 10px rgba(16, 24, 40, 0.07), 0 14px 28px rgba(16, 24, 40, 0.1);
}

.brand-card__head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 14px 0;
}

.brand-card__avatar {
  width: 38px;
  height: 38px;
  border: 1px solid var(--qc-line-strong);
  border-radius: 10px;
  object-fit: cover;
  flex: none;
}

.brand-card__avatar--text {
  display: grid;
  place-items: center;
  background: var(--qc-inset);
  color: var(--qc-ink-2);
  font-size: 15px;
  font-weight: 700;
}

.brand-card__ident {
  display: flex;
  flex-direction: column;
  line-height: 1.4;
  min-width: 0;
}

.brand-card__name {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--qc-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.brand-card__actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 4px;
  flex: none;
}

.brand-card__body {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 14px 0;
}

.brand-card__subtitle {
  margin: 0;
  min-height: 2.6em;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--qc-ink-2);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.brand-card__tags {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-height: 22px;
}

.brand-card__stats {
  display: flex;
  align-items: baseline;
  gap: 18px;
  padding-top: 2px;
}

.brand-card__stat {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.brand-card__stat-label {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.brand-card__stat b {
  font-size: 15px;
  color: var(--qc-ink);
}

.brand-card__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 10px;
  padding: 9px 14px;
  border-top: 1px solid var(--qc-line);
  font-size: 11px;
}

.brand-card__link {
  color: var(--qc-primary);
  flex: none;
}

.brand-empty {
  padding: 8px 12px 18px;
}

.empty-actions {
  display: flex;
  justify-content: center;
  gap: 8px;
}

.empty-hint {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.brand-pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 12px;
  border-top: 1px solid var(--qc-line);
}
</style>
