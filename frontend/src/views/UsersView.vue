<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">员工管理</h1>
        <p class="page__subtitle">
          录入员工、分配职能权限与可见账户。权限判定在服务端接口层完成，前端仅控制入口展示。
        </p>
      </div>
      <div class="users__actions">
        <el-button v-if="auth.can(PERMISSIONS.SYNC_RUN)" size="small" :loading="syncing" @click="handleSync">
          拉取今日数据
        </el-button>
        <el-button size="small" type="primary" @click="openCreate">新建员工</el-button>
      </div>
    </div>

    <section class="panel">
      <div class="panel__head">
        <h2 class="panel__title">员工列表（{{ rows.length }}）</h2>
        <span class="tag-soft">初始密码创建后须登录修改</span>
      </div>
      <el-table :data="rows" v-loading="loading" size="small" style="width: 100%">
        <el-table-column prop="username" label="用户名" width="130">
          <template #default="{ row }">
            <span class="mono">{{ row.username }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="姓名" width="110" />
        <el-table-column label="职能" width="110">
          <template #default="{ row }">
            <span class="tag-soft">{{ ROLE_LABEL[row.roleCode] || row.roleName }}</span>
          </template>
        </el-table-column>
        <el-table-column label="数据范围" width="200">
          <template #default="{ row }">
            <span class="tag-soft">
              {{ row.dataScope === 'all' ? '全部账户' : '仅绑定账户' }}
            </span>
            <span v-if="row.dataScope === 'bound'" class="muted" style="margin-left: 6px">
              {{ row.advertiserIds.length }} 个
            </span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <StatusLight
              :tone="row.status === 'active' ? 'ok' : 'off'"
              :label="row.status === 'active' ? '启用' : '停用'"
            />
          </template>
        </el-table-column>
        <el-table-column label="最近登录" width="160">
          <template #default="{ row }">
            <span class="mono muted">{{ formatTime(row.lastLoginAt) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" min-width="230">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link type="primary" size="small" @click="openReset(row)">重置密码</el-button>
            <el-button
              link
              :type="row.status === 'active' ? 'danger' : 'success'"
              size="small"
              :disabled="row.id === auth.user?.id"
              @click="toggleStatus(row)"
            >
              {{ row.status === 'active' ? '停用' : '启用' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <section class="panel" style="margin-top: 16px">
      <div class="panel__head">
        <h2 class="panel__title">角色权限矩阵</h2>
        <span class="muted" style="font-size: 12px">直播运营相关权限为二期占位</span>
      </div>
      <div class="roles">
        <div v-for="role in roles" :key="role.code" class="roles__card">
          <div class="roles__head">
            <strong>{{ role.name }}</strong>
            <span class="mono muted">{{ role.code }}</span>
          </div>
          <p class="roles__desc">{{ role.description || '—' }}</p>
          <div class="roles__perms">
            <span v-for="code in role.permissions" :key="code" class="tag-soft">{{ code }}</span>
          </div>
        </div>
      </div>
    </section>

    <UserFormDialog v-model="formVisible" :user="editingUser" :roles="roles" :accounts="accounts" @saved="load" />

    <el-dialog v-model="resetVisible" title="重置密码" width="420">
      <p class="muted" style="margin-top: 0">留空则由系统生成随机密码，重置后员工需重新登录并修改密码。</p>
      <el-input v-model="resetPassword" placeholder="新密码（至少 6 位，可留空）" show-password />
      <div v-if="generatedPassword" class="reset-result">
        <span class="muted">新密码：</span>
        <span class="mono">{{ generatedPassword }}</span>
      </div>
      <template #footer>
        <el-button @click="resetVisible = false">关闭</el-button>
        <el-button type="primary" :loading="resetting" @click="submitReset">确认重置</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { changeUserStatus, fetchRoles, fetchUsers, resetUserPassword, runSync } from '@/api/modules/admin'
import { fetchAdvertisers } from '@/api/modules/ops'
import UserFormDialog from '@/components/users/UserFormDialog.vue'
import StatusLight from '@/components/common/StatusLight.vue'
import { PERMISSIONS, ROLE_LABEL } from '@/constants'
import { useAccountStore } from '@/stores/account'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const accountStore = useAccountStore()

const rows = ref([])
const roles = ref([])
const accounts = ref([])
const loading = ref(false)
const syncing = ref(false)
const formVisible = ref(false)
const editingUser = ref(null)
const resetVisible = ref(false)
const resetting = ref(false)
const resetPassword = ref('')
const generatedPassword = ref('')
const resetTarget = ref(null)

const formatTime = (value) => (value ? value.replace('T', ' ').slice(0, 16) : '-')

const load = async () => {
  loading.value = true
  try {
    rows.value = await fetchUsers()
  } finally {
    loading.value = false
  }
}

const loadMeta = async () => {
  const [roleList, accountList] = await Promise.all([fetchRoles(), fetchAdvertisers()])
  roles.value = roleList
  accounts.value = accountList
}

const openCreate = () => {
  editingUser.value = null
  formVisible.value = true
}

const openEdit = (row) => {
  editingUser.value = row
  formVisible.value = true
}

const toggleStatus = async (row) => {
  const next = row.status === 'active' ? 'disabled' : 'active'
  try {
    await ElMessageBox.confirm(
      next === 'disabled' ? `确认停用「${row.name}」？停用后无法登录。` : `确认启用「${row.name}」？`,
      '确认',
      { type: 'warning' },
    )
  } catch (error) {
    return
  }
  await changeUserStatus(row.id, next)
  ElMessage.success(next === 'disabled' ? '已停用' : '已启用')
  load()
}

const openReset = (row) => {
  resetTarget.value = row
  resetPassword.value = ''
  generatedPassword.value = ''
  resetVisible.value = true
}

const submitReset = async () => {
  if (resetPassword.value && resetPassword.value.length < 6) {
    ElMessage.warning('新密码至少 6 位')
    return
  }
  resetting.value = true
  try {
    const data = await resetUserPassword(resetTarget.value.id, {
      password: resetPassword.value || undefined,
    })
    generatedPassword.value = data.password
    ElMessage.success('密码已重置')
  } finally {
    resetting.value = false
  }
}

const handleSync = async () => {
  syncing.value = true
  try {
    await runSync({ days: 1 })
    ElMessage.success('已提交同步，稍后刷新面板查看')
    await accountStore.loadAccounts()
  } finally {
    syncing.value = false
  }
}

onMounted(async () => {
  await Promise.all([load(), loadMeta()])
})
</script>

<style scoped>
.users__actions {
  display: flex;
  gap: 8px;
}

.roles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 14px;
  padding: 16px 18px;
}

.roles__card {
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  padding: 14px;
  background: var(--qc-card);
}

.roles__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.roles__desc {
  margin: 6px 0 10px;
  font-size: 12px;
  color: var(--qc-ink-3);
  min-height: 32px;
}

.roles__perms {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.reset-result {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: var(--qc-radius-sm);
  background: var(--qc-primary-soft);
}
</style>
