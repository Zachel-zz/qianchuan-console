<template>
  <el-table v-loading="loading" :data="hosts" size="small" style="width: 100%" row-key="hostId">
    <el-table-column label="主播 ID" width="150">
      <template #default="{ row }">
        <span class="mono">{{ row.hostId }}</span>
      </template>
    </el-table-column>
    <el-table-column label="昵称" min-width="120">
      <template #default="{ row }">
        <span v-if="row.name">{{ row.name }}</span>
        <QcUnavailable v-else kind="empty" reason="主播台账缺少姓名" />
      </template>
    </el-table-column>
    <el-table-column label="别名" min-width="170">
      <template #default="{ row }">
        <template v-if="(row.aliases || []).length">
          <span>{{ visibleAliases(row.aliases) }}</span>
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
    <el-table-column label="所属矩阵号" min-width="200">
      <template #default="{ row }">
        <div class="matrix-tags">
          <span v-for="matrix in row.matrices" :key="matrix.id" class="tag-soft">
            {{ matrix.name }}
          </span>
          <QcUnavailable v-if="!row.matrices?.length" kind="empty" reason="没有矩阵号绑定关系" />
        </div>
      </template>
    </el-table-column>
    <el-table-column label="主主播" width="130">
      <template #default="{ row }">
        <template v-if="row.isPrimary">
          <span class="tag-soft">主</span>
          <span class="muted primary-matrix">{{ primaryMatrixNames(row) }}</span>
        </template>
        <span v-else class="muted">否</span>
      </template>
    </el-table-column>
    <el-table-column label="状态" width="96">
      <template #default="{ row }">
        <StatusLight
          :tone="hostActive(row) ? 'ok' : 'off'"
          :label="hostActive(row) ? '在岗' : '停用 / 离岗'"
        />
      </template>
    </el-table-column>
    <el-table-column v-if="canManage" label="操作" width="112" fixed="right">
      <template #default="{ row }">
        <el-popover trigger="click" placement="left" :width="320">
          <template #reference>
            <el-button link type="primary" size="small">管理绑定</el-button>
          </template>
          <p class="popover-title">按矩阵号维护绑定关系</p>
          <div v-for="matrix in row.matrices" :key="matrix.id" class="binding-line">
            <span class="binding-line__name">{{ matrix.name }}</span>
            <span v-if="matrix.isPrimary" class="tag-soft">主</span>
            <el-button
              v-else
              link
              type="primary"
              size="small"
              @click="emit('set-primary', { host: row, matrix })"
            >
              设为主播
            </el-button>
            <el-button link type="danger" size="small" @click="emit('unbind', { host: row, matrix })">
              解绑
            </el-button>
          </div>
        </el-popover>
      </template>
    </el-table-column>
    <template #empty>
      <el-empty description="暂无主播。主播从主播台账选择或新建，绑定到具体矩阵号。" :image-size="72" />
    </template>
  </el-table>
</template>

<script setup>
import QcUnavailable from '@/components/common/QcUnavailable.vue'
import StatusLight from '@/components/common/StatusLight.vue'

defineProps({
  // 按 hostId 去重后的主播列表：{ hostId, name, aliases[], isPrimary, status, enabled, matrices[] }
  hosts: { type: Array, default: () => [] },
  canManage: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['set-primary', 'unbind'])

const visibleAliases = (aliases) => aliases.slice(0, 3).join('、')
const hostActive = (row) => row.enabled !== false && row.status !== 'ended'
const primaryMatrixNames = (row) =>
  (row.matrices || [])
    .filter((matrix) => matrix.isPrimary)
    .map((matrix) => matrix.name)
    .join('、')
</script>

<style scoped>
.alias-more {
  margin-left: 5px;
  font-size: 11px;
  color: var(--qc-ink-3);
  border-bottom: 1px dashed var(--qc-ink-3);
  cursor: help;
}

.matrix-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.primary-matrix {
  margin-left: 5px;
  font-size: 11px;
}

.popover-title {
  margin: 0 0 8px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.binding-line {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 0;
  border-top: 1px solid var(--qc-line);
}

.binding-line__name {
  flex: 1;
  min-width: 0;
  font-size: 12.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
