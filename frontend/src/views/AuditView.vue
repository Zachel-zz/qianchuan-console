<template>
  <div class="page">
    <div class="page__head">
      <div>
        <h1 class="page__title">操作审计</h1>
        <p class="page__subtitle">
          全量记录登录、员工变更、批量预览/执行/回滚。非管理员仅可查看自己的操作记录。
        </p>
      </div>
      <div class="audit__filters">
        <el-input
          v-model="filters.username"
          size="small"
          placeholder="操作人"
          clearable
          style="width: 130px"
          @keyup.enter="reload"
        />
        <el-input
          v-model="filters.action"
          size="small"
          placeholder="动作，如 batch"
          clearable
          style="width: 150px"
          @keyup.enter="reload"
        />
        <el-button size="small" type="primary" @click="reload">查询</el-button>
      </div>
    </div>

    <section class="panel">
      <div class="panel__head">
        <h2 class="panel__title">审计日志</h2>
        <span class="tag-soft">共 {{ total }} 条</span>
      </div>
      <el-table :data="rows" v-loading="loading" size="small" style="width: 100%">
        <el-table-column label="时间" width="170">
          <template #default="{ row }">
            <span class="mono">{{ formatTime(row.createdAt) }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="username" label="操作人" width="110" />
        <el-table-column label="动作" width="180">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ row.action }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="对象" width="170">
          <template #default="{ row }">
            <span class="muted">{{ row.resourceType || '-' }}</span>
            <span v-if="row.resourceId" class="mono"> #{{ row.resourceId }}</span>
          </template>
        </el-table-column>
        <el-table-column label="详情" min-width="320">
          <template #default="{ row }">
            <div class="audit__detail mono">{{ stringify(row.detail) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="结果" width="90">
          <template #default="{ row }">
            <el-tag :type="row.result === 'fail' ? 'danger' : 'success'" size="small">
              {{ row.result === 'fail' ? '失败' : '成功' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="ip" label="IP" width="130">
          <template #default="{ row }">
            <span class="mono muted">{{ row.ip || '-' }}</span>
          </template>
        </el-table-column>
      </el-table>
      <div class="audit__pager">
        <el-pagination
          v-model:current-page="filters.page"
          v-model:page-size="filters.pageSize"
          :total="total"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          background
          @current-change="load"
          @size-change="reload"
        />
      </div>
    </section>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'

import { fetchAuditLogs } from '@/api/modules/admin'

const rows = ref([])
const total = ref(0)
const loading = ref(false)
const filters = reactive({ page: 1, pageSize: 20, username: '', action: '' })

const stringify = (detail) => {
  if (!detail || !Object.keys(detail).length) return '-'
  try {
    return JSON.stringify(detail)
  } catch (error) {
    return String(detail)
  }
}

const formatTime = (value) => (value ? value.replace('T', ' ').slice(0, 19) : '-')

const load = async () => {
  loading.value = true
  try {
    const data = await fetchAuditLogs({
      page: filters.page,
      pageSize: filters.pageSize,
      username: filters.username || undefined,
      action: filters.action || undefined,
    })
    rows.value = data.items || []
    total.value = data.total || 0
  } finally {
    loading.value = false
  }
}

const reload = () => {
  filters.page = 1
  load()
}

onMounted(load)
</script>

<style scoped>
.audit__filters {
  display: flex;
  align-items: center;
  gap: 8px;
}

.audit__detail {
  max-width: 520px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--qc-ink-2);
}

.audit__pager {
  display: flex;
  justify-content: flex-end;
  padding: 14px 18px;
  border-top: 1px solid var(--qc-line);
}
</style>
