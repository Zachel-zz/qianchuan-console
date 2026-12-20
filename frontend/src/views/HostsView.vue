<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">主播信息库</h1>
        <p class="page__subtitle">
          主播是独立主数据，可串场多个直播间；本页只维护主播台账，不绑定品牌或抖音号。
          关联千川账户仅作匹配范围参考，排班与录屏匹配仍按账户维度生效。
        </p>
      </div>
      <div class="page__actions">
        <el-button v-if="canEdit" size="small" type="primary" @click="openCreate">
          新建主播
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
      description="当前展示的是前端内置示例数据，仅用于验证页面结构；新建、编辑、停用仍会调用真实接口，示例模式下不伪造成功。"
    />

    <div class="panel host-filter">
      <div class="host-filter__body">
        <el-input
          v-model="keyword"
          size="small"
          clearable
          class="host-filter__search"
          placeholder="搜索姓名 / host_id / 别名 / 千川账户 / 标签"
        />
        <el-select v-model="statusFilter" size="small" class="host-filter__select">
          <el-option label="全部状态" value="all" />
          <el-option label="在岗" value="active" />
          <el-option label="已停用" value="disabled" />
        </el-select>
        <el-button size="small" @click="resetFilters">重置</el-button>
        <span class="host-filter__hint muted">
          {{ loadState ? '台账当前不可用' : `共 ${rows.length} 条台账` }}
        </span>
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
        <h2 class="panel__title">{{ panelTitle }}</h2>
        <span class="tag-soft">主数据不区分品牌</span>
      </div>
      <el-table v-loading="loading" :data="filteredRows" size="small" style="width: 100%" row-key="hostId">
        <el-table-column label="主播" min-width="190">
          <template #default="{ row }">
            <div class="host-cell">
              <img v-if="avatarOf(row)" :src="avatarOf(row)" class="host-cell__avatar" alt="" />
              <span v-else class="host-cell__avatar host-cell__avatar--text">
                {{ initialOf(row.name || row.hostId) }}
              </span>
              <div class="host-cell__text">
                <span class="host-cell__name">{{ row.name || '— 不可用' }}</span>
                <span class="mono muted">{{ row.hostId }}</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="别名" min-width="150">
          <template #default="{ row }">
            <template v-if="(row.aliases || []).length">
              <span>{{ (row.aliases || []).slice(0, 3).join('、') }}</span>
              <el-tooltip
                v-if="row.aliases.length > 3"
                :content="row.aliases.join('、')"
                placement="top"
                :show-after="120"
              >
                <span class="alias-more">+{{ row.aliases.length - 3 }}</span>
              </el-tooltip>
            </template>
            <span v-else class="muted">无别名</span>
          </template>
        </el-table-column>
        <el-table-column label="关联千川账户（只读）" min-width="200">
          <template #default="{ row }">
            <div v-if="(row.advertiserIds || []).length" class="host-accounts">
              <span v-for="advertiserId in row.advertiserIds" :key="advertiserId" class="tag-soft">
                {{ accountName(advertiserId) || advertiserId }}
                <span v-if="accountName(advertiserId)" class="mono muted">{{ advertiserId }}</span>
              </span>
            </div>
            <span v-else class="muted">未关联</span>
          </template>
        </el-table-column>
        <el-table-column label="标签" min-width="140">
          <template #default="{ row }">
            <div v-if="(row.tags || []).length" class="host-tags">
              <span v-for="tag in row.tags" :key="tag" class="tag-soft">{{ tag }}</span>
            </div>
            <span v-else class="muted">无标签</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="96">
          <template #default="{ row }">
            <StatusLight
              :tone="isActive(row) ? 'ok' : 'off'"
              :label="isActive(row) ? '在岗' : '已停用'"
            />
          </template>
        </el-table-column>
        <el-table-column label="备注" min-width="150">
          <template #default="{ row }">
            <el-tooltip
              v-if="row.note"
              :content="row.note"
              placement="top"
              :show-after="200"
            >
              <span class="host-note">{{ row.note }}</span>
            </el-tooltip>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="更新时间" width="150">
          <template #default="{ row }">
            <span class="mono muted">{{ formatTime(row.updatedAt) }}</span>
          </template>
        </el-table-column>
        <el-table-column v-if="canEdit" label="操作" width="130" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button
              link
              :type="isActive(row) ? 'danger' : 'success'"
              size="small"
              @click="toggleStatus(row)"
            >
              {{ isActive(row) ? '停用' : '启用' }}
            </el-button>
          </template>
        </el-table-column>
        <template #empty>
          <el-empty :description="emptyDescription" :image-size="88">
            <div class="empty-actions">
              <el-button v-if="canEdit && loadState !== 'notReady'" size="small" type="primary" @click="openCreate">
                新建主播
              </el-button>
              <el-button size="small" @click="load">重试</el-button>
            </div>
            <p v-if="loadState === 'notReady'" class="empty-hint">
              主播台账是独立主数据；后端补 avatar / bio / tags / status 字段后本页自动可用。
            </p>
          </el-empty>
        </template>
      </el-table>
    </section>

    <el-dialog
      v-model="formVisible"
      :title="editingHost ? '编辑主播' : '新建主播'"
      width="560px"
      @open="syncForm"
    >
      <el-alert
        v-if="formError"
        class="dialog-alert"
        type="warning"
        :closable="false"
        show-icon
        :title="formError"
      />
      <el-form ref="formRef" :model="form" :rules="rules" label-width="92px">
        <el-form-item label="主播 ID" prop="hostId">
          <el-input
            v-model="form.hostId"
            :disabled="Boolean(editingHost)"
            maxlength="64"
            placeholder="host_id，全局唯一，创建后不可改"
          />
        </el-form-item>
        <el-form-item label="姓名" prop="name">
          <el-input v-model="form.name" maxlength="64" placeholder="主播昵称 / 姓名" />
        </el-form-item>
        <el-form-item label="别名">
          <el-input v-model="form.aliases" placeholder="多个别名用逗号分隔，用于录屏匹配" />
        </el-form-item>
        <el-form-item label="关联千川账户">
          <el-select
            v-model="form.advertiserIds"
            multiple
            filterable
            allow-create
            default-first-option
            collapse-tags
            collapse-tags-tooltip
            placeholder="选择账户，或直接输入 advertiser_id"
            style="width: 100%"
          >
            <el-option
              v-for="account in accounts"
              :key="account.advertiserId"
              :label="`${account.name}（${account.advertiserId}）`"
              :value="account.advertiserId"
            />
          </el-select>
          <p class="form-hint">仅作匹配范围参考，不改变直播排班与报表口径。</p>
        </el-form-item>
        <el-form-item label="头像地址">
          <el-input v-model="form.avatarUrl" maxlength="512" placeholder="留空则列表显示姓名首字" />
        </el-form-item>
        <el-form-item label="简介">
          <el-input v-model="form.bio" type="textarea" :autosize="{ minRows: 2, maxRows: 4 }" maxlength="400" />
        </el-form-item>
        <el-form-item label="标签">
          <el-input v-model="form.tags" placeholder="多个标签用逗号分隔，如：主力、代播" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.note" type="textarea" :autosize="{ minRows: 2, maxRows: 4 }" maxlength="400" />
        </el-form-item>
        <el-form-item label="在岗">
          <el-switch v-model="form.enabled" />
          <span class="form-hint">停用后不再出现在可选列表，历史排班与录屏匹配不受影响</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import { fetchLiveHosts, hostErrorText, hostRequestState, saveLiveHost } from '@/api/modules/hosts'
import { mockHostList } from '@/api/modules/hostMock'
import StatusLight from '@/components/common/StatusLight.vue'
import { PERMISSIONS } from '@/constants'
import { useAccountStore } from '@/stores/account'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const auth = useAuthStore()
const accountStore = useAccountStore()

const canEdit = computed(() => auth.can(PERMISSIONS.LIVE_TASK_EDIT))
const isDemo = computed(() => route.query.mock === '1')

const rows = ref([])
const loading = ref(false)
const loadState = ref('')
const loadError = ref('')
const keyword = ref('')
const statusFilter = ref('all')

const formVisible = ref(false)
const submitting = ref(false)
const formError = ref('')
const editingHost = ref(null)
const formRef = ref(null)
const form = reactive({
  hostId: '',
  name: '',
  aliases: '',
  advertiserIds: [],
  avatarUrl: '',
  bio: '',
  tags: '',
  note: '',
  enabled: true,
})

const accounts = computed(() => accountStore.accounts || [])
const accountNameMap = computed(() => {
  const map = {}
  for (const account of accounts.value) map[account.advertiserId] = account.name
  return map
})
const accountName = (advertiserId) => accountNameMap.value[advertiserId] || ''

const isActive = (row) =>
  row.status ? row.status === 'active' : row.enabled !== false
const avatarOf = (row) => row.avatarUrl || row.avatar || ''
const initialOf = (text) => (text ? String(text).trim().slice(0, 1).toUpperCase() : '主')
const formatTime = (value) => (value ? String(value).replace('T', ' ').slice(0, 16) : '—')
const splitList = (text) =>
  String(text || '')
    .split(/[,，;；\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)

const panelTitle = computed(() =>
  loadState.value ? '主播列表' : `主播列表（${filteredRows.value.length}）`,
)

const filteredRows = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  return rows.value.filter((row) => {
    if (statusFilter.value !== 'all' && (isActive(row) ? 'active' : 'disabled') !== statusFilter.value) {
      return false
    }
    if (!text) return true
    const haystack = [
      row.hostId,
      row.name,
      ...(row.aliases || []),
      ...(row.advertiserIds || []).flatMap((advertiserId) => [
        advertiserId,
        accountName(advertiserId),
      ]),
      ...(row.tags || []),
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()
    return haystack.includes(text)
  })
})

const emptyDescription = computed(() => {
  if (loadState.value === 'notReady') return '主播台账接口未就绪（HTTP 404）'
  if (loadState.value === 'forbidden') return '当前账号没有主播库查看权限'
  if (loadError.value) return `加载失败：${loadError.value}`
  if (rows.value.length) return '没有匹配的主播'
  return '暂无主播'
})

const load = async () => {
  loading.value = true
  loadError.value = ''
  try {
    if (isDemo.value) {
      rows.value = mockHostList().items
    } else {
      const data = await fetchLiveHosts({ enabled_only: false })
      rows.value = data?.items || []
    }
    loadState.value = ''
  } catch (error) {
    const state = hostRequestState(error)
    loadState.value = state.kind
    loadError.value = state.text
    // 保留旧数据，不清空已渲染的台账
  } finally {
    loading.value = false
  }
}

const resetFilters = () => {
  keyword.value = ''
  statusFilter.value = 'all'
}

const rules = {
  hostId: [
    { required: true, message: '请输入 host_id', trigger: 'blur' },
    { pattern: /^[A-Za-z0-9_-]+$/, message: 'host_id 只允许字母、数字、- 和 _', trigger: 'blur' },
  ],
  name: [{ required: true, message: '请输入主播姓名', trigger: 'blur' }],
}

const openCreate = () => {
  editingHost.value = null
  formVisible.value = true
}

const openEdit = (row) => {
  editingHost.value = row
  formVisible.value = true
}

const syncForm = () => {
  formError.value = ''
  const host = editingHost.value || {}
  Object.assign(form, {
    hostId: host.hostId || '',
    name: host.name || '',
    aliases: (host.aliases || []).join(', '),
    advertiserIds: [...(host.advertiserIds || [])],
    avatarUrl: host.avatarUrl || host.avatar || '',
    bio: host.bio || '',
    tags: (host.tags || []).join(', '),
    note: host.note || '',
    enabled: host.enabled !== false && host.status !== 'disabled',
  })
  formRef.value?.clearValidate()
}

const buildPayload = () => ({
  hostId: form.hostId.trim(),
  name: form.name.trim(),
  aliases: splitList(form.aliases),
  advertiserIds: form.advertiserIds,
  avatarUrl: form.avatarUrl.trim(),
  bio: form.bio,
  tags: splitList(form.tags),
  note: form.note,
  enabled: form.enabled,
  // 后端补 status 字段前以 enabled 为准；补字段后两者一致
  status: form.enabled ? 'active' : 'disabled',
})

const submit = async () => {
  if (isDemo.value) {
    ElMessage.warning('示例模式只读：请去掉 ?mock=1 后调用真实接口')
    return
  }
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  formError.value = ''
  submitting.value = true
  try {
    await saveLiveHost(buildPayload())
    ElMessage.success(editingHost.value ? '主播信息已保存' : '主播已创建')
    formVisible.value = false
    await load()
  } catch (error) {
    formError.value = hostErrorText(error)
  } finally {
    submitting.value = false
  }
}

const toggleStatus = async (row) => {
  if (isDemo.value) {
    ElMessage.warning('示例模式只读：请去掉 ?mock=1 后调用真实接口')
    return
  }
  const nextActive = !isActive(row)
  try {
    await ElMessageBox.confirm(
      nextActive
        ? `确认启用「${row.name || row.hostId}」？启用后会重新出现在可选列表。`
        : `确认停用「${row.name || row.hostId}」？停用后不再出现在可选列表，历史排班与录屏匹配不受影响。`,
      nextActive ? '启用主播' : '停用主播',
      { type: 'warning' },
    )
  } catch (error) {
    return
  }
  try {
    await saveLiveHost({
      hostId: row.hostId,
      name: row.name || '',
      aliases: row.aliases || [],
      advertiserIds: row.advertiserIds || [],
      avatarUrl: avatarOf(row),
      bio: row.bio || '',
      tags: row.tags || [],
      note: row.note || '',
      enabled: nextActive,
      status: nextActive ? 'active' : 'disabled',
    })
    ElMessage.success(nextActive ? '已启用' : '已停用')
    await load()
  } catch (error) {
    ElMessage.error(hostErrorText(error))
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

.host-filter {
  margin-bottom: 12px;
}

.host-filter__body {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 10px 12px;
}

.host-filter__search {
  width: 340px;
}

.host-filter__select {
  width: 136px;
}

.host-filter__hint {
  margin-left: auto;
  font-size: 11.5px;
}

.host-cell {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.host-cell__avatar {
  width: 27px;
  height: 27px;
  border: 1px solid var(--qc-line-strong);
  border-radius: 50%;
  object-fit: cover;
  flex: none;
}

.host-cell__avatar--text {
  display: grid;
  place-items: center;
  background: var(--qc-inset);
  color: var(--qc-ink-2);
  font-size: 11px;
  font-weight: 700;
}

.host-cell__text {
  display: flex;
  flex-direction: column;
  line-height: 1.35;
  min-width: 0;
}

.host-cell__name {
  font-size: 12.5px;
  color: var(--qc-ink);
}

.host-accounts,
.host-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.alias-more {
  margin-left: 5px;
  font-size: 11px;
  color: var(--qc-ink-3);
  border-bottom: 1px dashed var(--qc-ink-3);
  cursor: help;
}

.host-note {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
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

.dialog-alert {
  margin-bottom: 12px;
}

.form-hint {
  margin: 4px 0 0;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--qc-ink-3);
}
</style>
