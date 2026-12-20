<template>
  <div class="lb-top__scroll">
    <table class="lb-top__table">
      <colgroup>
        <col class="lb-top__col-name" />
        <col class="lb-top__col-kind" />
        <col class="lb-top__col-cost" />
        <col class="lb-top__col-roi" />
        <col class="lb-top__col-order" />
        <col class="lb-top__col-gmv" />
        <col class="lb-top__col-boost" />
      </colgroup>
      <thead>
        <tr>
          <th>素材</th>
          <th>来源</th>
          <th class="num" title="素材整体消耗，含该素材在主计划/其他任务中的消耗">整体消耗</th>
          <th class="num" title="净成交金额 ÷ 消耗，1h 归因、去退">净ROI</th>
          <th class="num" title="1h 净成交订单数（去退）">净成交单数</th>
          <th class="num" title="1h 净成交金额（去退）">净成交金额</th>
          <th class="num">追投状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="material in materials" :key="material.materialId">
          <td class="lb-top__name" :title="materialTitle(material)">
            <div class="lb-top__mate">
              <RoomAvatar
                v-if="material.kind === 'live_screen'"
                size="sm"
                :src="room.awemeAvatar || room.roomAvatar"
                :name="room.roomTitle || room.anchorName || room.advertiserName"
              />
              <MaterialCover
                v-else-if="isNumericId(material.materialId)"
                :advertiser-id="room.advertiserId"
                :material-id="String(material.materialId)"
                :size="30"
                :radius="5"
              />
              <div class="lb-top__mate-text">
                <div class="lb-top__name-text">
                  <a
                    v-if="material.awemeUrl"
                    class="lb-top__name-link"
                    :href="material.awemeUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                    :title="`${material.name || ''}（点击打开抖音主页视频）`"
                    @click.stop
                  >{{ material.name }}</a>
                  <template v-else>{{ material.name }}</template>
                  <span v-if="materialLockLabel(material)" class="lb-top__lock">
                    {{ materialLockLabel(material) }}
                  </span>
                </div>
                <div v-if="isNumericId(material.materialId)" class="lb-top__mid">
                  ID {{ material.materialId }}
                  <span v-if="material.materialSourceLabel"> · {{ material.materialSourceLabel }}</span>
                </div>
              </div>
            </div>
          </td>
          <td class="lb-top__kind" :title="material.kindLabel || ''">
            {{ materialSourceShort(material.kind) }}
          </td>
          <td class="num">¥{{ formatMoney(material.cost) }}</td>
          <td class="num">
            <template v-if="material.roiAvailable">
              {{ formatRoi(material.roi) }}
              <span v-if="material.roiLowSample" class="lb-top__flag">低</span>
            </template>
            <span v-else class="lb-top__zero">无成交</span>
          </td>
          <td class="num">{{ formatNumber(material.settleOrderCount) }}</td>
          <td class="num">¥{{ formatMoney(material.settleAmount) }}</td>
          <td class="num">
            <span
              v-if="material.adjustable === false"
              class="lb-top__boost is-blocked"
              :title="materialLockReason(material)"
            >不可调控</span>
            <span
              v-else
              class="lb-top__boost"
              :class="`is-${material.boostStatus || 'unknown'}`"
            >
              {{ material.boostLabel || '未知' }}
            </span>
          </td>
        </tr>
        <!-- 画面缺少数据时固定占一行：显示「—/无数据」，不让平台 40000 变成整卡红字 -->
        <tr v-if="screenPlaceholder" class="lb-top__screen-empty">
          <td class="lb-top__name">
            <div class="lb-top__mate">
              <RoomAvatar
                size="sm"
                :src="room.awemeAvatar || room.roomAvatar"
                :name="room.roomTitle || room.anchorName || room.advertiserName"
              />
              <div class="lb-top__mate-text">
                <div class="lb-top__name-text">直播间画面</div>
                <div class="lb-top__mid">
                  {{ screenStatus?.available === false ? '平台本次未返回画面数据' : '本场无画面消耗行' }}
                </div>
              </div>
            </div>
          </td>
          <td class="lb-top__kind">画面</td>
          <td class="num">—</td>
          <td class="num">—</td>
          <td class="num">—</td>
          <td class="num">—</td>
          <td class="num"><span class="lb-top__screen-none" :title="screenReason">无数据</span></td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import MaterialCover from '@/components/common/MaterialCover.vue'
import RoomAvatar from '@/components/common/RoomAvatar.vue'
import { formatMoney, formatNumber, formatRoi } from '@/utils/format'
import {
  isNumericId,
  materialLockLabel,
  materialLockReason,
  materialSourceShort,
  materialTitle,
} from '@/utils/liveMaterial'

const props = defineProps({
  materials: { type: Array, default: () => [] },
  room: { type: Object, default: () => ({}) },
})

// 后端 screenStatus：available=false 表示平台本次没返回画面（如 code=40000 下游依赖错误）；
// available=true 且 rowCount=0 表示本场确实没有画面消耗行。两种情况都显示「—/无数据」。
const screenStatus = computed(() => props.room?.screenStatus || null)
const screenPlaceholder = computed(() => {
  const status = screenStatus.value
  if (!status) return false
  if (status.available === false) return true
  return Number(status.rowCount || 0) === 0
})
const screenReason = computed(() => {
  const status = screenStatus.value
  if (status?.available === false) {
    return `直播间画面数据暂不可用：${status.error || '平台本次未返回'}；点「刷新」可重试，视频素材与账户指标不受影响`
  }
  return '本场报表没有直播间画面消耗行，不计入卡片「共 N 条」'
})
</script>

<style scoped>
.lb-top__scroll {
  max-height: 320px;
  overflow-y: auto;
}

.lb-top__table {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
  font-size: 10.5px;
}

/* 列宽走 colgroup 百分比：素材名固定占第一列（长名只在本列省略），
   其余 6 列统一 11% 等分——单直播间与多直播间共用同一比例，不写死像素。 */
.lb-top__col-name {
  width: 34%;
}

.lb-top__col-kind,
.lb-top__col-cost,
.lb-top__col-roi,
.lb-top__col-order,
.lb-top__col-gmv,
.lb-top__col-boost {
  width: 11%;
}

.lb-top__table th {
  padding: 4px;
  text-align: left;
  font-weight: 500;
  color: var(--qc-ink-3);
  border-bottom: 1px solid var(--qc-line);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 11px;
}

.lb-top__table th.num,
.lb-top__table td.num {
  text-align: right;
}

.lb-top__table td {
  padding: 5px 4px;
  border-bottom: 1px dashed var(--qc-line);
  vertical-align: middle;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.lb-top__table tr:last-child td {
  border-bottom: none;
}

.lb-top__table td:nth-child(3),
.lb-top__table td:nth-child(4),
.lb-top__table td:nth-child(5),
.lb-top__table td:nth-child(6),
.lb-top__table td:nth-child(7) {
  text-align: right;
}

/* 来源列（第 2 列）：表头与数据一起居中，避免文字紧贴素材列、右侧留白过多 */
.lb-top__table th:nth-child(2),
.lb-top__table td:nth-child(2) {
  text-align: center;
}

.lb-top__table td.lb-top__kind {
  font-size: 9.5px;
  color: var(--qc-ink-3);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.lb-top__flag {
  display: inline-block;
  margin-left: 2px;
  padding: 0 2px;
  font-size: 9px;
  line-height: 13px;
  color: var(--qc-ink-3);
  border: 1px solid var(--qc-line);
  border-radius: 3px;
}

/* 列宽只有 34px：不用 el-tag（自带 padding 会溢出），用紧凑文字保证一眼可见 */
.lb-top__zero {
  font-size: 10px;
  color: var(--qc-danger);
}

/* 画面无数据占位行：整行压低对比度，明确是「—」而不是 0 消耗 */
.lb-top__screen-empty td {
  color: var(--qc-ink-3);
  background: #fafafa;
}

.lb-top__screen-none {
  display: inline-block;
  padding: 0 4px;
  border-radius: 3px;
  border: 1px solid var(--qc-line);
  font-size: 9.5px;
  color: var(--qc-ink-2);
  white-space: nowrap;
}

.lb-top__boost {
  font-size: 9.5px;
  color: var(--qc-ink-3);
}

.lb-top__boost.is-PROCESSING {
  color: var(--qc-warning);
}

.lb-top__boost.is-FROZEN {
  color: var(--qc-primary);
}

/* 未加入投放 / 不可投：灰色底 + 删除线不适用，用低饱和告警色，避免被当成可点按钮 */
.lb-top__boost.is-blocked {
  display: inline-block;
  padding: 1px 4px;
  border-radius: 4px;
  border: 1px solid rgba(180, 83, 9, 0.35);
  background: rgba(180, 83, 9, 0.08);
  color: #b45309;
  font-weight: 600;
  white-space: nowrap;
}

.lb-top__lock {
  display: inline-block;
  margin-left: 4px;
  padding: 0 4px;
  border-radius: 3px;
  background: rgba(180, 83, 9, 0.1);
  color: #b45309;
  font-size: 9.5px;
  line-height: 14px;
  font-weight: 600;
  vertical-align: 1px;
  white-space: nowrap;
}

.lb-top__name {
  overflow: hidden;
}

.lb-top__mate {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.lb-top__mate-text {
  min-width: 0;
  flex: 1;
}

.lb-top__name-text {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* 授权抖音号的主页视频：标题可点跳转 */
.lb-top__name-link {
  color: var(--el-color-primary);
  text-decoration: none;
}

.lb-top__name-link:hover {
  text-decoration: underline;
}

.lb-top__mid {
  margin-top: 1px;
  font-size: 9.5px;
  line-height: 1.4;
  letter-spacing: -0.35px;
  color: var(--qc-ink-3);
  font-variant-numeric: tabular-nums;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
</style>
