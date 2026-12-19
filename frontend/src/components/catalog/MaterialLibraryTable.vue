<template>
  <el-table
    v-loading="loading"
    :data="rows"
    row-key="key"
    size="small"
    border
    scrollbar-always-on
    :default-sort="{ prop: 'cost', order: 'descending' }"
    class="catalog-table"
  >
    <el-table-column type="expand" width="36">
      <template #default="{ row }">
        <div class="mdetail">
          <HScrollBox :min-width="1680">
          <div class="mdetail__meta">
            <span><b>素材 ID</b>{{ row.materialId || '—' }}</span>
            <span><b>账户</b>{{ row.advertiserName || row.advertiserId || '—' }}</span>
            <span><b>来源</b>{{ row.materialSource || '—' }}</span>
            <span><b>自选类型</b>{{ row.materialSelectType || '—' }}</span>
            <span><b>素材状态</b>{{ row.materialStatus || '—' }}</span>
            <span><b>审核状态</b>{{ row.auditStatus || '—' }}</span>
            <span><b>时长</b>{{ row.duration ? `${row.duration}s` : '—' }}</span>
            <span><b>投放天数</b>{{ row.days || '—' }}</span>
            <span>
              <b>千川标签</b>
              <FieldHint :content="METRIC_HINTS.materialAdvice" :label="row.materialAdvice || '—'" />
            </span>
            <span><b>视频类型</b>{{ row.materialVideoType || '—' }}</span>
            <span><b>素材创建时间</b>{{ row.materialCreateTime ? row.materialCreateTime.replace('T', ' ') : '—' }}</span>
            <span><b>aweme_item_id</b>{{ row.awemeItemId || '—' }}</span>
            <span><b>抖音号</b>{{ row.awemeIds || '—' }}</span>
            <span><b>直播间 ID</b>{{ row.roomIds?.join('、') || '—' }}</span>
          </div>

          <h4 class="mdetail__title">视频素材投放数据（同一素材基数，按所选时间段聚合）</h4>
          <table class="mtable">
            <thead>
              <tr>
                <th>口径</th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.materialCost" label="综合成本" />
                </th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.videoGmv" label="成交金额" />
                </th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.videoSettle" label="净成交金额" />
                </th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.roiNet" :label="NET_SETTLE_ROI_LABEL" />
                </th>
                <th class="num">
                  <FieldHint :content="PAY_ROI_HINT" :label="PAY_ROI_LABEL" />
                </th>
                <th class="num">订单数</th>
                <th class="num">净成交单</th>
                <th class="num">
                  <FieldHint :content="METRIC_HINTS.refund1h" label="退款金额" />
                </th>
                <th class="num">退款单</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="part in metricParts(row)" :key="part.label">
                <td>{{ part.label }}</td>
                <td class="num">¥{{ formatMoney(part.metrics.cost) }}</td>
                <td class="num">¥{{ formatMoney(part.metrics.gmv) }}</td>
                <td class="num">¥{{ formatMoney(part.metrics.settleAmount) }}</td>
                <td class="num">{{ formatRoi(part.metrics.roi) }}</td>
                <td class="num muted">{{ formatRoi(part.metrics.payRoi) }}</td>
                <td class="num">{{ formatNumber(part.metrics.orderCount) }}</td>
                <td class="num">{{ formatNumber(part.metrics.settleOrderCount) }}</td>
                <td class="num">¥{{ formatMoney(part.metrics.refundAmount) }}</td>
                <td class="num">{{ formatNumber(part.metrics.refundOrderCount) }}</td>
              </tr>
            </tbody>
          </table>

          <h4 class="mdetail__title">
            千川播放 / 点击数据（素材报表口径，按播放次数加权）
            <FieldHint :content="METRIC_HINTS.playMetrics" label="口径" />
          </h4>
          <table class="mtable">
            <thead>
              <tr>
                <th>口径</th>
                <th class="num">展示次数</th>
                <th class="num">点击次数</th>
                <th class="num">CTR</th>
                <th class="num">播放数</th>
                <th class="num">2秒播放率</th>
                <th class="num">2秒跳出率</th>
                <th class="num">3秒播放率</th>
                <th class="num">5秒播放率</th>
                <th class="num">10秒播放率</th>
                <th class="num">均播(秒)</th>
                <th class="num">完播率</th>
                <th class="num">点赞</th>
                <th class="num">评论</th>
                <th class="num">新增粉丝</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="part in playParts(row)" :key="part.label">
                <td>{{ part.label }}</td>
                <td class="num">{{ formatNumber(part.play.showCount) }}</td>
                <td class="num">{{ formatNumber(part.play.clickCount) }}</td>
                <td class="num">{{ formatPercentValue(part.play.ctr) }}</td>
                <td class="num">{{ formatNumber(part.play.playCount) }}</td>
                <td class="num">{{ formatPercentValue(part.play.play2sRate) }}</td>
                <td class="num">{{ formatPercentValue(part.play.bounce2sRate) }}</td>
                <td class="num">{{ formatPercentValue(part.play.play3sRate) }}</td>
                <td class="num">{{ formatPercentValue(part.play.play5sRate) }}</td>
                <td class="num">{{ formatPercentValue(part.play.play10sRate) }}</td>
                <td class="num">{{ formatNumber(part.play.avgWatchSec) }}</td>
                <td class="num">{{ formatPercentValue(part.play.playFinishRate) }}</td>
                <td class="num">{{ formatNumber(part.play.likeCount) }}</td>
                <td class="num">{{ formatNumber(part.play.commentCount) }}</td>
                <td class="num">{{ formatNumber(part.play.followCount) }}</td>
              </tr>
            </tbody>
          </table>
          <p v-if="!row.play?.available" class="mdetail__empty">
            该素材在所选时间段内没有千川播放/点击数据（2026-12-14 起同步的日期才有；零播放的素材也可能为空）。
          </p>

          <h4 class="mdetail__title">
            eCPM 拆解（eCPM = 出价 × CTR × CVR × 1000）
            <FieldHint :content="METRIC_HINTS.ecpm" label="口径" />
          </h4>
          <table class="mtable">
            <thead>
              <tr>
                <th>口径</th>
                <th class="num">综合成本</th>
                <th class="num">展示次数</th>
                <th class="num">点击次数</th>
                <th class="num">订单数</th>
                <th class="num">出价（转化成本）</th>
                <th class="num">CTR</th>
                <th class="num">CVR</th>
                <th class="num">eCPM</th>
                <th class="num">出价×CTR×CVR×1000</th>
                <th class="num">差异</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="part in ecpmParts(row)" :key="part.label">
                <td>{{ part.label }}</td>
                <td class="num">
                  <QcUnavailable
                    unavailable-text="-"
                    :value="part.ecpm.cost"
                    reason="缺少展示/点击/订单字段，eCPM 拆解无法计算"
                    kind="failure"
                    format="money"
                    prefix="¥"
                  />
                </td>
                <td class="num">{{ formatNumber(part.ecpm.showCount) }}</td>
                <td class="num">{{ formatNumber(part.ecpm.clickCount) }}</td>
                <td class="num">{{ formatNumber(part.ecpm.orderCount) }}</td>
                <td class="num">
                  <QcUnavailable
                    unavailable-text="-"
                    :value="part.ecpm.bid"
                    reason="缺少订单数，转化成本无法反推"
                    kind="zero"
                    format="money"
                    prefix="¥"
                  />
                </td>
                <td class="num">{{ formatPercentValue(part.ecpm.ctr) }}</td>
                <td class="num">{{ formatPercentValue(part.ecpm.cvr) }}</td>
                <td class="num">
                  <QcUnavailable
                    unavailable-text="-"
                    :value="part.ecpm.ecpm"
                    reason="缺少展示次数，eCPM 无法计算"
                    kind="failure"
                    format="money"
                    prefix="¥"
                  />
                </td>
                <td class="num">
                  <QcUnavailable
                    unavailable-text="-"
                    :value="part.ecpm.ecpmCheck"
                    reason="缺少出价/CTR/CVR，无法反算 eCPM"
                    kind="failure"
                    format="money"
                    prefix="¥"
                  />
                </td>
                <td class="num">{{ ecpmGapText(part.ecpm) }}</td>
              </tr>
            </tbody>
          </table>
          <p v-if="!row.ecpm?.total?.ecpm" class="mdetail__empty">
            缺展示次数，eCPM 无法计算（显示「—」）；2026-12-14 之前同步的日期没有展示/点击字段。
          </p>

          <h4 class="mdetail__title">
            抖店挂车视频数据（店铺后台口径 · 按抖音作品ID对齐）
            <FieldHint :content="METRIC_HINTS.doudianImport" label="口径" />
          </h4>
          <table v-if="row.doudian" class="mtable">
            <tbody>
              <tr>
                <td>统计周期</td><td>{{ row.doudian.period }}</td>
                <td>绑定商品</td><td>{{ row.doudian.productName || row.doudian.productId || '—' }}</td>
              </tr>
              <tr>
                <td>观看次数</td><td>{{ formatNumber(row.doudian.views) }}</td>
                <td>完播率</td><td>{{ formatPercentValue(row.doudian.finishRate) }}</td>
              </tr>
              <tr>
                <td>次均观看时长</td><td>{{ row.doudian.avgWatchSec == null ? '—' : `${row.doudian.avgWatchSec}s` }}</td>
                <td>引流直播间次数</td><td>{{ formatNumber(row.doudian.liveEntries) }}</td>
              </tr>
              <tr>
                <td>直播入口点击率</td><td>{{ formatPercentValue(row.doudian.liveEntryCtr) }}</td>
                <td>商品点击次数</td><td>{{ formatNumber(row.doudian.productClicks) }}</td>
              </tr>
              <tr>
                <td>短视频用户支付</td><td>¥{{ formatMoney(row.doudian.payAmount) }}</td>
                <td>成交订单</td><td>{{ formatNumber(row.doudian.orders) }}</td>
              </tr>
              <tr>
                <td>千次观看支付</td><td>¥{{ formatMoney(row.doudian.gpm) }}</td>
                <td>点赞 / 评论 / 关注</td>
                <td>{{ formatNumber(row.doudian.likes) }} / {{ formatNumber(row.doudian.comments) }} / {{ formatNumber(row.doudian.follows) }}</td>
              </tr>
            </tbody>
          </table>
          <p v-else class="mdetail__empty">
            这条素材没有对上抖店挂车视频（需要素材有抖音作品ID，且对应周期导入过抖店「挂车短视频」表）。
          </p>

          <h4 class="mdetail__title">素材 → 计划 → 商品 / 直播间</h4>
          <div v-if="row.plans?.length" class="mdetail__block">
            <div class="mdetail__subtitle">所属计划（{{ row.plans.length }}）</div>
            <table class="mtable">
              <thead>
                <tr>
                  <th>计划名</th>
                  <th>计划 ID</th>
                  <th>计划类型</th>
                  <th>自选类型</th>
                  <th>素材状态</th>
                  <th>审核状态</th>
                  <th class="num">素材快照消耗</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="plan in row.plans" :key="`${plan.planType}-${plan.planId}`">
                  <td :title="plan.planName || ''">{{ plan.planName || '—' }}</td>
                  <td class="mono">{{ plan.planId || '—' }}</td>
                  <td>{{ planTypeLabel(plan.planType) }}</td>
                  <td>{{ plan.materialSelectType || '—' }}</td>
                  <td>{{ plan.materialStatus || '—' }}</td>
                  <td>{{ plan.auditStatus || '—' }}</td>
                  <td class="num">¥{{ formatMoney(plan.statsCost) }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div v-if="row.products?.length" class="mdetail__block">
            <div class="mdetail__subtitle">挂车商品（{{ row.products.length }}）</div>
            <table class="mtable">
              <thead>
                <tr>
                  <th>商品</th>
                  <th>商品 ID</th>
                  <th>类目</th>
                  <th class="num">库存</th>
                  <th class="num">销量</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="product in row.products" :key="product.productId">
                  <td>
                    <div class="mcell">
                      <img v-if="product.imageUrl" :src="product.imageUrl" class="mcell__img" alt="" />
                      <span v-else class="mcell__img mcell__img--empty" />
                      <span>{{ product.name || '—' }}</span>
                    </div>
                  </td>
                  <td class="mono">{{ product.productId }}</td>
                  <td>{{ product.categoryName || '—' }}</td>
                  <td class="num">{{ product.stockNum ?? '—' }}</td>
                  <td class="num">{{ product.sellNum ?? '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="mdetail__empty">
            该素材没有挂车商品：商品计划投放数据为空，整行仍保留。
          </p>

          <div v-if="row.sessions?.length" class="mdetail__block">
            <div class="mdetail__subtitle">匹配到的直播场次（{{ row.sessions.length }}）</div>
            <table class="mtable">
              <thead>
                <tr>
                  <th>直播间 ID</th>
                  <th>直播间</th>
                  <th>主播</th>
                  <th>直播计划 ID</th>
                  <th>场次 ID</th>
                  <th>直播时间段</th>
                  <th class="num">场次消耗</th>
                  <th class="num">场次成交</th>
                  <th class="num">置信度</th>
                  <th>对齐方式</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="session in row.sessions" :key="session.sessionId">
                  <td class="mono">{{ session.roomId || '—' }}</td>
                  <td>{{ session.roomName || '—' }}</td>
                  <td>{{ session.anchorName || '—' }}</td>
                  <td class="mono">{{ session.livePlanId || '—' }}</td>
                  <td class="mono" :title="session.sessionId">{{ session.sessionId }}</td>
                  <td>{{ session.startAt || '—' }} ~ {{ session.endAt || '进行中' }}</td>
                  <td class="num">¥{{ formatMoney(session.cost) }}</td>
                  <td class="num">¥{{ formatMoney(session.gmv) }}</td>
                  <td class="num">{{ formatNumber(session.confidence) }}</td>
                  <td>{{ session.alignMethod || '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="mdetail__empty">所选时间段内未匹配到直播场次（可能只投商品计划或场次桥未覆盖）。</p>
          </HScrollBox>
        </div>
      </template>
    </el-table-column>

    <el-table-column label="素材" min-width="300" fixed>
      <template #default="{ row }">
        <div class="mcell">
          <MaterialCover
            :advertiser-id="row.advertiserId"
            :material-id="String(row.materialId)"
            :size="40"
            :radius="4"
          />
          <div class="mcell__text">
            <div class="mcell__title">
              <a
                v-if="row.awemeUrl"
                class="mcell__name mcell__name--link"
                :href="row.awemeUrl"
                target="_blank"
                rel="noopener noreferrer"
                :title="`${row.name || '未知素材'}（点击打开抖音主页视频）`"
                @click.stop
              >{{ row.name || '未知素材' }}</a>
              <div v-else class="mcell__name" :title="row.name">{{ row.name || '未知素材' }}</div>
              <el-tooltip
                v-if="caliberPending(row)"
                content="该素材有直播消耗，但所选周期未匹配到直播场次，场次归因待核"
                placement="top"
              >
                <el-tag
                  class="mcell__pending"
                  type="warning"
                  effect="plain"
                  size="small"
                  data-testid="qc-caliber-pending"
                  data-scope="material"
                  data-state="pending"
                >
                  待核
                </el-tag>
              </el-tooltip>
            </div>
            <div class="mcell__sub mono">
              ID {{ row.materialId }}
              <el-button link type="primary" size="small" @click="openVideo(row)">原片</el-button>
            </div>
          </div>
        </div>
      </template>
    </el-table-column>
    <el-table-column prop="advertiserName" label="账户" width="150" align="center" show-overflow-tooltip />
    <el-table-column label="综合成本" width="126" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.materialCost" label="综合成本" />
      </template>
      <template #default="{ row }">¥{{ formatMoney(row.total.cost) }}</template>
    </el-table-column>
    <el-table-column v-if="attached !== 'unattached'" label="直接成交综合成本" width="132" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.videoCost" label="直接成交综合成本" />
      </template>
      <template #default="{ row }">¥{{ formatMoney(row.product.cost) }}</template>
    </el-table-column>
    <el-table-column label="成交金额" width="110" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.videoGmv" label="成交金额" />
      </template>
      <template #default="{ row }">¥{{ formatMoney(row.total.gmv) }}</template>
    </el-table-column>
    <el-table-column label="净成交金额" width="115" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.videoSettle" label="净成交金额" />
      </template>
      <template #default="{ row }">¥{{ formatMoney(row.total.settleAmount) }}</template>
    </el-table-column>
    <el-table-column :label="NET_SETTLE_ROI_LABEL" width="150" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.roiNet" :label="NET_SETTLE_ROI_LABEL" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          unavailable-text="-"
          :value="row.total.roi"
          :reason="roiReason(row)"
          :kind="row.total.roi === 0 ? 'zero' : 'empty'"
          format="roi"
          zero-as-missing
        />
      </template>
    </el-table-column>
    <el-table-column label="订单数" width="85" align="center">
      <template #default="{ row }">{{ formatNumber(row.total.orderCount) }}</template>
    </el-table-column>
    <el-table-column label="净成交单" width="90" align="center">
      <template #default="{ row }">{{ formatNumber(row.total.settleOrderCount) }}</template>
    </el-table-column>
    <el-table-column label="CTR" width="76" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.playMetrics" label="CTR" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          unavailable-text="-"
          :value="row.play?.ctr"
          :reason="playReason(row, 'CTR')"
          :kind="row.play?.available ? 'zero' : 'empty'"
          format="percentValue"
          zero-as-missing
        />
      </template>
    </el-table-column>
    <el-table-column label="CVR" width="76" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.ecpm" label="CVR" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          unavailable-text="-"
          :value="row.ecpm?.total?.cvr"
          :reason="ecpmReason(row, 'CVR')"
          kind="zero"
          format="percentValue"
          zero-as-missing
        />
      </template>
    </el-table-column>
    <el-table-column label="eCPM" width="92" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.ecpm" label="eCPM" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          unavailable-text="-"
          :value="row.ecpm?.total?.ecpm"
          :reason="ecpmReason(row, 'eCPM')"
          kind="failure"
          format="money"
          prefix="¥"
        />
      </template>
    </el-table-column>
    <el-table-column label="转化成本(出价)" width="118" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.ecpm" label="转化成本(出价)" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          unavailable-text="-"
          :value="row.ecpm?.total?.bid"
          :reason="ecpmReason(row, '转化成本')"
          kind="zero"
          format="money"
          prefix="¥"
        />
      </template>
    </el-table-column>
    <el-table-column label="2秒跳出" width="84" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.playMetrics" label="2秒跳出" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          unavailable-text="-"
          :value="row.play?.bounce2sRate"
          :reason="playReason(row, '2秒跳出率')"
          :kind="row.play?.available ? 'zero' : 'empty'"
          format="percentValue"
          zero-as-missing
        />
      </template>
    </el-table-column>
    <el-table-column label="均播(秒)" width="84" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.playMetrics" label="均播(秒)" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          unavailable-text="-"
          :value="row.play?.avgWatchSec"
          :reason="playReason(row, '均播时长')"
          :kind="row.play?.available ? 'zero' : 'empty'"
          format="number"
        />
      </template>
    </el-table-column>
    <el-table-column label="完播率" width="84" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.playMetrics" label="完播率" />
      </template>
      <template #default="{ row }">
        <QcUnavailable
          unavailable-text="-"
          :value="row.play?.playFinishRate"
          :reason="playReason(row, '完播率')"
          :kind="row.play?.available ? 'zero' : 'empty'"
          format="percentValue"
          zero-as-missing
        />
      </template>
    </el-table-column>
    <el-table-column label="退款金额" width="110" align="center">
      <template #header>
        <FieldHint :content="METRIC_HINTS.refund1h" label="退款金额" />
      </template>
      <template #default="{ row }">¥{{ formatMoney(row.total.refundAmount) }}</template>
    </el-table-column>
    <el-table-column label="直播间" width="120" align="center">
      <template #default="{ row }">
        <div class="mcell__ellipsis" :title="row.roomIds?.length ? row.roomIds.join('、') : '—'">
          {{ row.roomIds?.length ? row.roomIds.join('、') : '—' }}
        </div>
        <div class="muted">{{ row.sessionCount ? `${row.sessionCount} 个场次` : '无场次' }}</div>
      </template>
    </el-table-column>
    <el-table-column label="直播时间段" min-width="190" align="center">
      <template #default="{ row }">
        <template v-if="row.sessionStartAt">
          {{ row.sessionStartAt }}<br />
          <span class="muted">~ {{ row.sessionEndAt || '进行中' }}</span>
        </template>
        <span v-else class="muted">—</span>
      </template>
    </el-table-column>
    <el-table-column label="商品 / 计划" width="140" align="center">
      <template #default="{ row }">
        <div>{{ row.products?.length ? `${row.products.length} 个商品` : '未挂车' }}</div>
        <div class="mcell__plans" :title="planHoverTitle(row)">
          <PlanListCell :plans="row.plans || []" />
        </div>
      </template>
    </el-table-column>
    <el-table-column label="投放天数" width="90" align="center" prop="days" />
  </el-table>

  <MaterialVideoDialog
    v-model="videoOpen"
    :advertiser-id="videoRow?.advertiserId || ''"
    :material-id="String(videoRow?.materialId || '')"
    :name="videoRow?.name || ''"
  />
</template>

<script setup>
import { ref } from 'vue'

import HScrollBox from '@/components/common/HScrollBox.vue'
import MaterialCover from '@/components/common/MaterialCover.vue'
import MaterialVideoDialog from '@/components/common/MaterialVideoDialog.vue'
import QcUnavailable from '@/components/common/QcUnavailable.vue'
import PlanListCell from '@/components/catalog/PlanListCell.vue'
import FieldHint from '@/components/catalog/FieldHint.vue'
import { METRIC_HINTS } from '@/constants/catalogHints'
import { NET_SETTLE_ROI_LABEL, PAY_ROI_HINT, PAY_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatMoneyOptional, formatNumber, formatPercentValue, formatRoi } from '@/utils/format'

defineProps({
  rows: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  attached: { type: String, default: 'attached' },
})

// 原片播放：直链是带签名的短时地址，统一走后端代理并落盘，前端只吃 blob
const videoOpen = ref(false)
const videoRow = ref(null)
const openVideo = (row) => {
  videoRow.value = row
  videoOpen.value = true
}

const metricParts = (row) => [
  { label: '合计（全部视频素材）', metrics: row.total || {} },
  { label: '推直播视频素材', metrics: row.live || {} },
  { label: '推商品计划视频素材（直接成交）', metrics: row.product || {} },
]

// 行内「待核」：有直播消耗但没对上直播场次，不按单素材做归因
const caliberPending = (row) =>
  Number(row.live?.cost || 0) > 0 && !(row.sessions || []).length

const playReason = (row, field) =>
  row.play?.available
    ? `有播放/展示数据，但${field}所需字段为 0 或缺失，无法计算`
    : '该素材在所选周期内没有千川播放/点击数据'

const ecpmReason = (row, field) =>
  row.ecpm?.total
    ? `${field}所需字段为 0 或缺失（展示/点击/订单不足），无法计算`
    : '该素材缺少 eCPM 拆解所需字段，无法计算'

const roiReason = (row) =>
  row.total?.roi
    ? ''
    : '该素材没有净成交，净成交综合ROI 无法计算'

// 商品/计划列：计划标签与计划名单行省略，悬停用 title 给出完整内容
const planHoverTitle = (row) =>
  (row.plans || [])
    .map((plan) => {
      const label = plan.label || (plan.planType === 'live' ? '直播计划' : '商品自选计划')
      return `${label}：${plan.planName || plan.planId || ''}`
    })
    .join('\n')

// 千川播放/点击：合计 + 推直播/推商品分侧（后端 playSides）
const playParts = (row) => {
  const sides = row.playSides || {}
  const parts = [{ label: '合计（全部视频素材）', play: row.play || {} }]
  if (sides.live) parts.push({ label: '推直播视频素材', play: sides.live })
  if (sides.product) parts.push({ label: '推商品计划视频素材（直接成交）', play: sides.product })
  return parts
}

const planTypeLabel = (value) =>
  value === 'product' ? '商品自选计划' : value === 'live' ? '直播计划' : value || '—'

// eCPM 拆解：合计 + 分侧，字段全部来自后端 fact_material_daily 口径
const ecpmParts = (row) => {
  const blocks = row.ecpm || {}
  const parts = [{ label: '合计（全部视频素材）', ecpm: blocks.total || {} }]
  if (blocks.live) parts.push({ label: '推直播视频素材', ecpm: blocks.live })
  if (blocks.product) parts.push({ label: '推商品计划视频素材（直接成交）', ecpm: blocks.product })
  return parts
}

// 还原值与实际 eCPM 的差异：只来自「出价/CTR/CVR」各自保留两位小数的舍入
const ecpmGapText = (block) => {
  if (block?.ecpm == null || block?.ecpmCheck == null) return '—'
  return formatMoneyOptional(block.ecpm - block.ecpmCheck)
}
</script>

<style scoped>
.catalog-table {
  width: 100%;
  font-size: 12px;
}

/* 行高统一：数据行固定 56px（封面 40px 定高），长标题/标签单行省略，不撑高 */
.catalog-table :deep(td.el-table__cell) {
  height: 56px;
  padding-top: 0;
  padding-bottom: 0;
}

/* 长文本单行省略，完整内容走 title 悬停 */
.mcell__ellipsis {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* 商品/计划：计划标签、计划名与 ID 只占一行，避免换行把行撑高 */
.catalog-table :deep(.plan-cell) {
  max-width: 100%;
  overflow: hidden;
}

.catalog-table :deep(.plan-cell--single) {
  flex-wrap: nowrap;
  max-width: 100%;
}

.catalog-table :deep(.plan-cell--single .el-tag) {
  flex: 0 1 auto;
  min-width: 0;
}

.catalog-table :deep(.plan-cell--single .el-tag__content) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mcell__plans {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.catalog-table :deep(.plan-cell__name) {
  min-width: 0;
}

.catalog-table :deep(.plan-cell__id) {
  flex: none;
  max-width: 70px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mcell {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.mcell__img {
  width: 30px;
  height: 30px;
  flex: none;
  border-radius: 3px;
  object-fit: cover;
  background: var(--qc-bg-soft);
}

.mcell__img--empty {
  display: inline-block;
}

.mcell__text {
  flex: 1 1 auto;
  min-width: 0;
}

.mcell__title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.mcell__title .mcell__name {
  flex: 1 1 auto;
  min-width: 0;
}

.mcell__pending {
  flex: none;
}

.mcell__name {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: var(--qc-ink);
}

/* 有抖音主页视频链接的标题：可点跳转，悬停下划线；其余素材保持纯文本 */
.mcell__name--link {
  display: block;
  color: var(--el-color-primary);
  text-decoration: none;
  cursor: pointer;
}

.mcell__name--link:hover {
  text-decoration: underline;
}

.mcell__sub {
  color: var(--qc-ink-3);
  font-size: 10.5px;
}

.mdetail {
  /* 与商品库一致：展开行按视口收口，横向滑块才会出现 */
  max-width: calc(100vw - 260px);
  padding: 12px 16px 16px;
  background: var(--qc-inset);
}

.mdetail__meta {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 6px 16px;
  font-size: 11.5px;
  color: var(--qc-ink-2);
}

.mdetail__meta b {
  display: inline-block;
  margin-right: 6px;
  color: var(--qc-ink-3);
  font-weight: 500;
}

.mdetail__title {
  margin: 14px 0 6px;
  font-size: 12.5px;
  color: var(--qc-ink);
}

.mdetail__block {
  margin-top: 12px;
}

.mdetail__subtitle {
  margin-bottom: 4px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--qc-ink-2);
}

.mdetail__empty {
  margin: 10px 0 0;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}

.mtable {
  width: 100%;
  border-collapse: collapse;
  font-size: 11px;
  background: var(--qc-card);
}

.mtable th,
.mtable td {
  padding: 4px 6px;
  border: 1px solid var(--qc-line);
  text-align: center;
  vertical-align: middle;
}

.mtable th {
  background: var(--qc-bg-soft);
  color: var(--qc-ink-3);
  font-weight: 500;
  white-space: nowrap;
}

.mtable td.num,
.mtable th.num {
  text-align: center;
  font-variant-numeric: tabular-nums;
}

.mtable .mono {
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
