<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">品牌管理</h1>
        <p class="page__subtitle">
          品牌基础信息与画像来自《四大服饰品牌详细画像报告》；账号与主播在本模块维护绑定关系。
          账号计数为接口返回的真实值，0 表示确实没有账号，不按缺数处理。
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
        <el-checkbox v-model="filters.hasHost" size="small">只看有主播</el-checkbox>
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
        <h2 class="panel__title">品牌列表（{{ total }}）</h2>
        <span class="tag-soft">按 sortOrder 升序</span>
      </div>
      <el-table v-loading="loading" :data="rows" size="small" style="width: 100%" row-key="id">
        <el-table-column prop="sortOrder" label="排序" width="66">
          <template #default="{ row }">
            <span class="mono num">{{ row.sortOrder ?? 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="品牌" min-width="210">
          <template #default="{ row }">
            <div class="brand-cell">
              <img v-if="row.logoUrl" :src="row.logoUrl" class="brand-cell__logo" alt="" />
              <span v-else class="brand-cell__logo brand-cell__logo--text">
                {{ initialOf(row.name) }}
              </span>
              <div class="brand-cell__text">
                <el-link type="primary" :underline="false" @click="openDetail(row)">
                  {{ row.name || '— 不可用' }}
                </el-link>
                <span class="mono muted">{{ row.code || '—' }}</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="副标题" min-width="210">
          <template #default="{ row }">
            <span v-if="row.subtitle">{{ row.subtitle }}</span>
            <QcUnavailable v-else kind="empty" reason="画像未导入" />
          </template>
        </el-table-column>
        <el-table-column label="品类" width="116">
          <template #default="{ row }">
            <span v-if="row.category">{{ row.category }}</span>
            <QcUnavailable v-else kind="empty" reason="品牌品类未维护" />
          </template>
        </el-table-column>
        <el-table-column label="账号（抖店/千川/矩阵号）" width="188">
          <template #default="{ row }">
            <div class="brand-counts">
              <span class="brand-counts__item">
                抖店 <b class="num">{{ accountCount(row, 'doudian') }}</b>
              </span>
              <span class="brand-counts__item">
                千川 <b class="num">{{ accountCount(row, 'qianchuan') }}</b>
              </span>
              <span class="brand-counts__item">
                矩阵号 <b class="num">{{ accountCount(row, 'matrix') }}</b>
              </span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="主播" width="70">
          <template #default="{ row }">
            <span class="num">{{ Number(row.hostCount ?? 0) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="画像状态" width="96">
          <template #default="{ row }">
            <el-tag :type="profileMeta(row.profileStatus).type" effect="plain" round size="small">
              {{ profileMeta(row.profileStatus).label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="更新时间" width="152">
          <template #default="{ row }">
            <span class="mono muted">{{ formatTime(row.updatedAt) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="168" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openDetail(row)">查看</el-button>
            <el-button v-if="canManage" link type="primary" size="small" @click="openEdit(row)">
              编辑
            </el-button>
            <el-tooltip
              v-if="canManage"
              :disabled="!accountTotal(row)"
              :content="`该品牌仍有 ${accountTotal(row)} 个账号，请先解绑或改为保留`"
              placement="top"
            >
              <span>
                <el-button
                  link
                  type="danger"
                  size="small"
                  :disabled="Boolean(accountTotal(row))"
                  @click="archive(row)"
                >
                  归档
                </el-button>
              </span>
            </el-tooltip>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty :description="emptyDescription" :image-size="88">
            <div class="empty-actions">
              <el-button v-if="canManage && loadState !== 'forbidden'" size="small" type="primary" @click="openCreate">
                新建品牌
              </el-button>
              <el-button size="small" @click="load">重试</el-button>
            </div>
            <p v-if="loadState === 'notReady'" class="empty-hint">
              品牌数据由后端 seed 导入，前端不读取 seed、不编造账号与主播；接口合入后本页自动可用。
            </p>
          </el-empty>
        </template>
      </el-table>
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
  hasHost: false,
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
const accountCount = (row, type) => Number(row.accountCounts?.[type] ?? 0)
const accountTotal = (row) =>
  accountCount(row, 'doudian') + accountCount(row, 'qianchuan') + accountCount(row, 'matrix')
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
  if (filters.hasHost) params.hasHost = true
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
  Object.assign(filters, { keyword: '', category: '', profileStatus: '', status: 'active', hasHost: false })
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
  if (accountTotal(row)) {
    ElMessage.warning(`该品牌仍有 ${accountTotal(row)} 个账号，请先解绑或改为保留`)
    return
  }
  try {
    await ElMessageBox.confirm(
      `确认归档「${row.name}」？归档为软删，默认列表不再展示，品牌下的主播绑定关系会保留。`,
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

.brand-cell {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.brand-cell__logo {
  width: 28px;
  height: 28px;
  border: 1px solid var(--qc-line-strong);
  border-radius: var(--qc-radius-sm);
  object-fit: cover;
  flex: none;
}

.brand-cell__logo--text {
  display: grid;
  place-items: center;
  background: var(--qc-inset);
  color: var(--qc-ink-2);
  font-size: 12px;
  font-weight: 700;
}

.brand-cell__text {
  display: flex;
  flex-direction: column;
  line-height: 1.35;
  min-width: 0;
}

.brand-counts {
  display: flex;
  gap: 10px;
  flex-wrap: nowrap;
}

.brand-counts__item {
  color: var(--qc-ink-3);
  font-size: 11.5px;
  white-space: nowrap;
}

.brand-counts__item b {
  color: var(--qc-ink);
  font-weight: 600;
  margin-left: 2px;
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
