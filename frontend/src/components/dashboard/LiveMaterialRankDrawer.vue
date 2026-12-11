<template>
  <el-drawer
    v-model="visible"
    :title="account ? `${account.name} · 素材排行` : '素材排行'"
    size="72%"
    @open="load"
  >
    <div class="rank">
      <div class="rank__bar">
        <div class="rank__head">
          <span class="rank__time">
            数据截至
            <b class="mono">{{ dataAsOf }}</b>
            <template v-if="room">· 本场直播</template>
          </span>
          <el-tooltip v-if="room" placement="top" :show-after="120" :width="460">
            <template #content>
              <div class="rank__tip">{{ materialCountTip(room) }}</div>
            </template>
            <span class="muted rank__count">
              共 <b class="num">{{ room.materialCount ?? 0 }}</b> 条
            </span>
          </el-tooltip>
        </div>
        <div class="rank__actions">
          <el-radio-group v-model="sort" size="small" @change="load">
            <el-radio-button value="cost">按消耗</el-radio-button>
            <el-radio-button value="roi">按 ROI</el-radio-button>
          </el-radio-group>
          <el-button size="small" :loading="loading" @click="load">刷新</el-button>
        </div>
      </div>

      <el-alert
        v-if="error"
        :title="error"
        type="error"
        :closable="false"
        show-icon
      />

      <template v-else-if="room">
        <p class="rank__scope">{{ materialCountSentence(room) }}</p>
        <p v-if="sort === 'roi'" class="rank__note">
          没有净成交（ROI 为 0 或空）的素材排在末尾并标注「无成交」；消耗不足 ¥1 的素材也排到末尾，不参与高 ROI 排名。
        </p>
        <LiveMaterialRankTable
          v-if="room.topMaterials?.length"
          :materials="room.topMaterials"
          :room="room"
        />
        <el-empty v-else :description="room.missing?.topMaterials || '本场暂无素材消耗'" :image-size="72" />
      </template>

      <template v-else-if="!loading">
        <el-empty description="当前没有正在直播的直播间" :image-size="72">
          <p class="rank__empty-desc">
            只有投放状态为「直播中 / 投放中（DELIVERY_OK）」的账户才会出现在这里。
            若确认正在直播，可能是状态探测失败，可点「刷新」重试。
          </p>
          <ul v-if="skipped.length" class="rank__skipped">
            <li v-for="item in skipped" :key="item.advertiserId">
              {{ item.advertiserName || item.advertiserId }}：{{ item.reason }}
            </li>
          </ul>
        </el-empty>
      </template>
    </div>
  </el-drawer>
</template>

<script setup>
import { computed, ref } from 'vue'

import { fetchLiveBoard } from '@/api/modules/ops'
import { describeApiError } from '@/api/request'
import LiveMaterialRankTable from '@/components/dashboard/LiveMaterialRankTable.vue'
import { formatUtcDateTime } from '@/utils/format'
import { materialCountSentence, materialCountTip } from '@/utils/liveMaterial'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  account: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue'])

const visible = computed({
  get: () => props.modelValue,
  set: (value) => emit('update:modelValue', value),
})

const sort = ref('cost')
const loading = ref(false)
const error = ref('')
const board = ref(null)

const rooms = computed(() => board.value?.rooms || [])
const room = computed(
  () => rooms.value.find((item) => item.advertiserId === props.account?.advertiserId) || rooms.value[0] || null,
)
const skipped = computed(() => board.value?.skipped || [])
const dataAsOf = computed(() =>
  board.value?.generatedAt ? formatUtcDateTime(board.value.generatedAt) : '—',
)

// 与直播大屏同一条 /dashboard/live-board 数据：排序由后端 material_sort 决定，
// 素材范围固定为直播视频素材 + 直播间画面，商品素材不进入
const load = async () => {
  const advertiserId = props.account?.advertiserId
  if (!advertiserId) return
  loading.value = true
  error.value = ''
  try {
    board.value = await fetchLiveBoard(
      {
        advertiser_ids: advertiserId,
        material_sort: sort.value,
        material_limit: 50,
      },
      { silent: true },
    )
  } catch (err) {
    board.value = null
    error.value = describeApiError(err)
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.rank {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.rank__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.rank__head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.rank__time {
  font-weight: 600;
}

.rank__count {
  font-size: 12px;
}

.rank__actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.rank__scope,
.rank__note {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}

.rank__empty-desc {
  margin: 0;
  max-width: 520px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--qc-ink-3);
}

.rank__skipped {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.rank__tip {
  white-space: pre-line;
}
</style>
