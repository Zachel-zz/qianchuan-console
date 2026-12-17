<template>
  <section class="panel diagnosis">
    <div class="panel__head diagnosis__head">
      <div class="diagnosis__title">
        <h2 class="panel__title">素材诊断</h2>
        <span class="tag-soft">自然周口径（周一 ~ 周日）</span>
        <el-select
          v-model="weekStart"
          size="small"
          style="width: 190px"
          :loading="loading"
          @change="load"
        >
          <el-option
            v-for="week in weekOptions"
            :key="week.start"
            :value="week.start"
            :label="week.label"
          />
        </el-select>
        <span v-if="diagnosis?.week" class="muted diagnosis__note">
          {{ diagnosis.week.start }} ~ {{ diagnosis.week.end }}
          <template v-if="!diagnosis.week.isComplete"> · 进行中（盘中值，环比仅供参考）</template>
        </span>
      </div>
      <div class="diagnosis__actions">
        <el-tooltip
          :content="llmConfigured ? `拉片模型：${llmModel}；对当前板块消耗 TOP 素材跑原片理解（后台执行）` : '需在 backend/.env 配置 MATERIAL_LLM_API_KEY 后可用'"
          placement="top"
        >
          <span>
            <el-button
              size="small"
              type="primary"
              plain
              :disabled="!llmConfigured || analyzing"
              :loading="analyzing"
              @click="runAnalysis(false)"
            >
              AI 拉片 TOP10
            </el-button>
          </span>
        </el-tooltip>
        <el-dropdown trigger="click" @command="exportReport">
          <el-button size="small" :loading="exporting">
            导出报告<el-icon class="el-icon--right"><arrow-down /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="week">本周诊断周报（HTML）</el-dropdown-item>
              <el-dropdown-item command="month">本月诊断月报（HTML）</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button size="small" :loading="loading" @click="load">重新诊断</el-button>
      </div>
    </div>

    <el-alert
      v-if="errorMessage"
      type="warning"
      :closable="false"
      :title="errorMessage"
      class="diagnosis__error"
    />

    <el-tabs v-model="activeSection" class="diagnosis__tabs">
      <el-tab-pane
        v-for="(section, key) in sections"
        :key="key"
        :name="key"
      >
        <template #label>
          {{ section.label }}
          <el-badge
            v-if="section.worryMaterials?.length"
            :value="section.worryMaterials.length"
            type="warning"
            class="diagnosis__badge"
          />
        </template>

        <template v-if="section">
          <!-- 环比卡（自然周 vs 上周） -->
          <div class="diagnosis__cards">
            <div v-for="card in wowCards(section)" :key="card.label" class="diagnosis__card">
              <div class="diagnosis__card-k">{{ card.label }}</div>
              <div class="diagnosis__card-v">{{ card.value }}</div>
              <div class="diagnosis__card-delta" :class="deltaClass(card.delta)">
                {{ card.deltaText }}
              </div>
            </div>
          </div>

          <!-- 板块结论 -->
          <div v-if="section.insights?.length" class="diagnosis__insights">
            <div v-for="(insight, i) in section.insights" :key="i" class="diagnosis__insight">
              <div class="diagnosis__insight-title">{{ insight.title }}</div>
              <div class="diagnosis__insight-detail">{{ insight.detail }}</div>
            </div>
          </div>

          <div class="diagnosis__benchmark">
            <span>{{ section.benchmark?.sampleNote }}</span>
            <span>板块中位 ROI：{{ section.benchmark?.roiMedian ? section.benchmark.roiMedian.toFixed(2) : '—' }}</span>
            <span>板块中位成本：¥{{ section.benchmark?.costMedian?.toFixed(2) ?? '—' }}</span>
            <span v-if="Object.keys(section.verdictSummary || {}).length">
              状态分布：{{ verdictSummary(section.verdictSummary) }}
            </span>
          </div>

          <!-- 新素材卡 -->
          <div class="diagnosis__new">
            <span class="diagnosis__new-title">新素材（本周首次进投放池）</span>
            <span>
              <b>{{ section.newMaterials?.count ?? 0 }}</b> / {{ section.newMaterials?.total ?? 0 }} 条
            </span>
            <span>消耗 {{ money(section.newMaterials?.cost) }}（占板块 {{ pct(section.newMaterials?.costShare) }}）</span>
            <span>净成交 {{ money(section.newMaterials?.settleAmount) }}（占板块 {{ pct(section.newMaterials?.settleShare) }}）</span>
            <span>
              新素材 ROI：
              {{ section.newMaterials?.roi != null ? section.newMaterials.roi.toFixed(2) : '—' }}
            </span>
          </div>

          <!-- 类型占比（含新素材拆分） -->
          <div class="diagnosis__mix">
            <div v-for="group in mixGroups(section)" :key="group.label" class="diagnosis__mix-group">
              <div class="diagnosis__mix-title">{{ group.label }}</div>
              <table class="diagnosis__mix-table">
                <thead>
                  <tr>
                    <th>类型</th>
                    <th class="num">条数</th>
                    <th class="num">新素材</th>
                    <th class="num">消耗占比</th>
                    <th class="num">ROI</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="bucket in group.buckets" :key="bucket.label">
                    <td>{{ bucket.label }}</td>
                    <td class="num">{{ bucket.count }}</td>
                    <td class="num diagnosis__new-count">{{ bucket.newCount }}</td>
                    <td class="num">{{ pct(bucket.costShare) }}</td>
                    <td class="num">{{ bucket.roi != null ? bucket.roi.toFixed(2) : '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- 人群分析（原片拉片） -->
          <div class="diagnosis__audience">
            <div class="diagnosis__mix-title">
              人群分析（原片拉片{{ llmConfigured ? ` · ${llmModel}` : ' · 未配置模型' }})
              <el-tag v-if="insightProgress(section)" size="small" type="info" effect="plain">
                {{ insightProgress(section) }}
              </el-tag>
            </div>
            <p v-if="!section.audience?.covered" class="diagnosis__audience-empty">
              {{ section.audience?.note || '本板块暂无拉片数据。' }}
            </p>
            <template v-else>
              <p class="diagnosis__audience-note">
                拉片覆盖 {{ section.audience.covered }}/{{ section.audience.total }} 条（占板块消耗 {{ pct(section.audience.coveredCostShare) }}）；按素材消耗加权。
              </p>
              <div class="diagnosis__audience-grid">
                <div v-for="row in audienceRows(section, key)" :key="row.label" class="diagnosis__audience-item">
                  <span class="diagnosis__audience-k">{{ row.label }}</span>
                  <span class="diagnosis__audience-v">{{ row.value }}</span>
                </div>
              </div>
            </template>
          </div>

          <!-- 千川真实留存曲线（素材报表 2/3/5/10 秒播放率），按拉片形态分组 -->
          <div v-if="section.audience?.retention" class="diagnosis__retention">
            <div class="diagnosis__mix-title">
              留存曲线（千川素材报表 · 按播放次数加权）
              <el-tooltip :content="section.audience.retentionNote || ''" placement="top">
                <span class="diagnosis__hint">口径</span>
              </el-tooltip>
            </div>
            <div class="diagnosis__retention-overall">
              <span>板块整体 {{ section.audience.retention.materials }} 条</span>
              <span>CTR {{ fmtPct(section.audience.retention.ctr) }}</span>
              <span>2秒跳出 <b :class="retentionClass(section.audience.retention.bounce2sRate, 'bounce')">{{ fmtPct(section.audience.retention.bounce2sRate) }}</b></span>
              <span>3秒播放 {{ fmtPct(section.audience.retention.play3sRate) }}</span>
              <span>5秒播放 {{ fmtPct(section.audience.retention.play5sRate) }}</span>
              <span>10秒播放 {{ fmtPct(section.audience.retention.play10sRate) }}</span>
              <span>均播 {{ fmtSec(section.audience.retention.avgWatchSec) }}</span>
              <span>完播 {{ fmtPct(section.audience.retention.playFinishRate) }}</span>
            </div>
            <table v-if="section.audience.retentionByForm?.length" class="diagnosis__mix-table">
              <thead>
                <tr>
                  <th>内容形态（拉片）</th>
                  <th class="num">条数</th>
                  <th class="num">播放数</th>
                  <th class="num">CTR</th>
                  <th class="num">2秒跳出</th>
                  <th class="num">3秒</th>
                  <th class="num">5秒</th>
                  <th class="num">10秒</th>
                  <th class="num">均播</th>
                  <th class="num">完播</th>
                  <th class="num">综合成本</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="item in section.audience.retentionByForm" :key="item.label">
                  <td>{{ item.label }}</td>
                  <td class="num">{{ item.materials }}</td>
                  <td class="num">{{ item.playCount }}</td>
                  <td class="num">{{ fmtPct(item.ctr) }}</td>
                  <td class="num" :class="retentionClass(item.bounce2sRate, 'bounce')">{{ fmtPct(item.bounce2sRate) }}</td>
                  <td class="num">{{ fmtPct(item.play3sRate) }}</td>
                  <td class="num">{{ fmtPct(item.play5sRate) }}</td>
                  <td class="num">{{ fmtPct(item.play10sRate) }}</td>
                  <td class="num">{{ fmtSec(item.avgWatchSec) }}</td>
                  <td class="num">{{ fmtPct(item.playFinishRate) }}</td>
                  <td class="num">¥{{ item.cost.toFixed(0) }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="diagnosis__audience-note">
              还没有「拉片 + 千川播放数据」都齐的素材，按形态分组的留存曲线要等两边都覆盖后才出。
            </p>
          </div>

          <!-- 拉片断点 vs 千川播放曲线落差对照（校准拉片准确度） -->
          <div v-if="section.breakpointAlignment" class="diagnosis__bp">
            <div class="diagnosis__mix-title">
              拉片断点 vs 千川播放曲线（校准拉片准确度）
              <el-tooltip :content="section.breakpointAlignment.note || ''" placement="top">
                <span class="diagnosis__hint">口径</span>
              </el-tooltip>
            </div>
            <div class="diagnosis__bp-summary">
              <span>
                可对照 <b>{{ align(section).comparable }}</b> / 有消耗素材 {{ align(section).total }} 条
                （已拉片 {{ align(section).pulled }}）
              </span>
              <span>
                断点一致率
                <b>{{ pct(align(section).consistentRate) }}</b>
                （{{ align(section).consistent }}/{{ align(section).comparable }}）
              </span>
              <span>
                平均落差 <b>{{ fmtSec(align(section).avgGapAbs) }}</b>
                <span v-if="align(section).avgGap != null" class="muted">
                  （带符号 {{ fmtSignedSec(align(section).avgGap) }}）
                </span>
              </span>
              <span>模型断点均 {{ fmtSec(align(section).avgModelSec) }} / 实际掉点均 {{ fmtSec(align(section).avgActualSec) }}</span>
              <span class="muted">一致阈值 ±{{ align(section).toleranceSec }}s；实际掉点 = 2 秒留存跌到一半的秒数</span>
            </div>
            <p class="diagnosis__audience-note">
              {{ align(section).sampleNote }}
              <span v-if="align(section).counts?.noBreakPoint">
                · {{ align(section).counts.noBreakPoint }} 条拉片把断点标成「不适用/无」（引流素材无购买断点），不参与一致率
              </span>
              <span v-if="align(section).counts?.unread">
                · {{ align(section).counts.unread }} 条未拉片
              </span>
              <span v-if="align(section).counts?.noDropPoint">
                · {{ align(section).counts.noDropPoint }} 条留存未跌破基线一半
              </span>
            </p>
            <table v-if="align(section).byForm?.length" class="diagnosis__mix-table diagnosis__bp-form">
              <thead>
                <tr>
                  <th>内容形态（拉片）</th>
                  <th class="num">可对照</th>
                  <th class="num">一致</th>
                  <th class="num">一致率</th>
                  <th class="num">平均绝对落差</th>
                  <th class="num">模型断点均</th>
                  <th class="num">实际掉点均</th>
                  <th class="num">综合成本</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="group in align(section).byForm" :key="group.form">
                  <td>
                    {{ group.form }}
                    <span v-if="group.materials < 5" class="diagnosis__bp-small">样本不足</span>
                  </td>
                  <td class="num">{{ group.materials }}</td>
                  <td class="num">{{ group.consistent }}</td>
                  <td class="num">{{ pct(group.consistentRate) }}</td>
                  <td class="num">{{ fmtSec(group.avgGapAbs) }}</td>
                  <td class="num">{{ fmtSec(group.avgModelSec) }}</td>
                  <td class="num">{{ fmtSec(group.avgActualSec) }}</td>
                  <td class="num">¥{{ group.cost.toFixed(0) }}</td>
                </tr>
              </tbody>
            </table>
            <el-table
              :data="align(section).items"
              size="small"
              class="diagnosis__table diagnosis__bp-table"
              :max-height="360"
            >
              <el-table-column label="素材" min-width="200">
                <template #default="{ row }">
                  <div class="diagnosis__name" :title="row.name">{{ row.name || row.materialId }}</div>
                  <div class="diagnosis__meta mono">{{ row.materialId }} · ¥{{ row.cost.toFixed(0) }}</div>
                </template>
              </el-table-column>
              <el-table-column label="内容形态" width="140">
                <template #default="{ row }">
                  <span :class="{ muted: !row.form }">{{ row.form || '—' }}</span>
                </template>
              </el-table-column>
              <el-table-column label="模型断点" width="120">
                <template #default="{ row }">
                  <template v-if="row.breakPoint">
                    {{ row.breakPoint }}
                    <span v-if="row.modelAnchor" class="diagnosis__bp-small">{{ row.modelAnchor }}</span>
                  </template>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
              <el-table-column label="模型秒" width="76" align="right">
                <template #default="{ row }">{{ fmtSec(row.modelSec) }}</template>
              </el-table-column>
              <el-table-column label="2秒" width="66" align="right">
                <template #default="{ row }">{{ fmtPct(row.play2sRate) }}</template>
              </el-table-column>
              <el-table-column label="3秒" width="66" align="right">
                <template #default="{ row }">{{ fmtPct(row.play3sRate) }}</template>
              </el-table-column>
              <el-table-column label="5秒" width="66" align="right">
                <template #default="{ row }">{{ fmtPct(row.play5sRate) }}</template>
              </el-table-column>
              <el-table-column label="10秒" width="66" align="right">
                <template #default="{ row }">{{ fmtPct(row.play10sRate) }}</template>
              </el-table-column>
              <el-table-column label="实际掉点" width="82" align="right">
                <template #default="{ row }">{{ fmtSec(row.actualSec) }}</template>
              </el-table-column>
              <el-table-column label="落差" width="80" align="right">
                <template #default="{ row }">
                  <span v-if="row.gapSec == null" class="muted">—</span>
                  <span v-else :class="gapClass(row.gapSec)">{{ fmtSignedSec(row.gapSec) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="判定" width="130">
                <template #default="{ row }">
                  <el-tag :type="bpTagType(row.status)" size="small" effect="plain">{{ row.status }}</el-tag>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <!-- 素材明细 -->
          <el-empty
            v-if="!section.materials?.length"
            description="该板块本周没有消耗 ≥ ¥30 的素材（成本过小的样本不进诊断，避免误导）"
            :image-size="72"
          />
          <el-table
            v-else
            :data="section.materials"
            size="small"
            class="diagnosis__table"
            :max-height="480"
          >
            <el-table-column label="素材" min-width="220">
              <template #default="{ row }">
                <div class="diagnosis__name" :title="row.name">
                  {{ row.name }}
                  <el-tag v-if="row.isNew" size="small" type="primary" effect="dark">新</el-tag>
                </div>
                <div class="diagnosis__meta mono">{{ row.advertiserName }} · {{ row.materialId }}</div>
              </template>
            </el-table-column>
            <el-table-column label="诊断" width="100">
              <template #default="{ row }">
                <el-tag :type="verdictTagType(row.verdict)" size="small" effect="dark">
                  {{ row.verdict }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="综合成本" width="100" align="right">
              <template #default="{ row }">¥{{ row.cost.toFixed(2) }}</template>
            </el-table-column>
            <el-table-column :label="NET_SETTLE_ROI_LABEL" width="96" align="right">
              <template #default="{ row }">
                <span :class="{ 'muted': row.roi == null }">{{ row.roi == null ? '无成交' : row.roi.toFixed(2) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="净成交" width="100" align="right">
              <template #default="{ row }">¥{{ row.settleAmount.toFixed(2) }}</template>
            </el-table-column>
            <el-table-column label="1h退款率" width="86" align="right">
              <template #default="{ row }">
                <span :class="{ 'diagnosis__refund-high': row.refundRate != null && row.refundRate >= 0.3 }">
                  {{ row.refundRate == null ? '—' : (row.refundRate * 100).toFixed(1) + '%' }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="留存（千川）" width="150">
              <template #default="{ row }">
                <div v-if="row.play?.available" class="diagnosis__meta">
                  <span :class="{ 'diagnosis__refund-high': row.play.bounce2sRate != null && row.play.bounce2sRate >= 75 }">
                    跳出 {{ fmtPct(row.play.bounce2sRate) }}
                  </span>
                  · 均播 {{ fmtSec(row.play.avgWatchSec) }} · 完播 {{ fmtPct(row.play.playFinishRate) }}
                </div>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="挂车" width="60" align="center">
              <template #default="{ row }">
                <span v-if="row.hasProduct" class="diagnosis__attached">挂{{ row.productCount }}</span>
                <span v-else class="muted">未挂</span>
              </template>
            </el-table-column>
            <el-table-column label="选题标签" width="150">
              <template #default="{ row }">
                <template v-if="row.topics?.length">
                  <el-tag v-for="topic in row.topics" :key="topic" size="small" effect="plain" class="diagnosis__topic">
                    {{ topic }}
                  </el-tag>
                </template>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="可改问题 / 复制点" min-width="260">
              <template #default="{ row }">
                <div class="diagnosis__issues">
                  <div v-for="(issue, i) in row.issues" :key="i" class="diagnosis__issue">
                    <span class="diagnosis__issue-dot">·</span>{{ issue }}
                  </div>
                  <div v-for="(reason, i) in row.goodReasons" :key="'g' + i" class="diagnosis__good">
                    <span class="diagnosis__issue-dot">✓</span>{{ reason }}
                  </div>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </template>
      </el-tab-pane>
    </el-tabs>

    <p class="diagnosis__tip">
      自然周口径（周一~周日，北京日），默认上一个完整自然周，环比上一自然周；新素材 = 本周首次产生消耗的素材。
      roi = {{ NET_SETTLE_ROI_LABEL }}（净成交 ÷ 综合成本），与素材库完全一致。
      数据层结论由规则引擎生成；人群/内容类型来自原片拉片（多模态模型按画面与话术推断），未拉片素材不参与。
      「AI 拉片」需原片通道可用（素材库「原片」按钮能播放）且已配置拉片模型。
    </p>
  </section>
</template>

<script setup>
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowDown } from '@element-plus/icons-vue'

import {
  analyzeDiagnosisMaterials,
  fetchDiagnosisInsights,
  fetchDiagnosisReport,
  fetchMaterialDiagnosis,
} from '@/api/modules/ops'
import { NET_SETTLE_ROI_LABEL } from '@/constants/metricMeta'
import { useAccountStore } from '@/stores/account'
import { describeApiError } from '@/api/request'

const accountStore = useAccountStore()
const loading = ref(false)
const errorMessage = ref('')
const activeSection = ref('product')
const diagnosis = ref(null)
const sections = ref({})
// 周选择器：默认空 = 后端取上一个完整自然周；首个周由接口返回的 week 回填
const weekStart = ref('')
const analyzing = ref(false)
const exporting = ref(false)

const weekOptions = ref([])
const llmConfigured = ref(false)
const llmModel = ref('')

const money = (value) => `¥${Number(value || 0).toFixed(2)}`
const pct = (value) => (value == null ? '—' : `${(value * 100).toFixed(1)}%`)
// 千川报表比率已是百分数（73.15 → 73.15%）；均播单位秒
const fmtPct = (value) => (value == null ? '—' : `${Number(value).toFixed(1)}%`)
const fmtSec = (value) => (value == null ? '—' : `${Number(value).toFixed(1)}s`)
// 2 秒跳出率 ≥75% 标红（开间周样本中位数约 66%，75% 以上属于明显留不住）
const retentionClass = (value, kind) => (kind === 'bounce' && value != null && value >= 75 ? 'diagnosis__refund-high' : '')

// 拉片断点对照：section.breakpointAlignment 为空时给默认结构，模板里少写空判断
const align = (section) => section.breakpointAlignment || {}
// 落差带符号：正 = 实际掉点比模型判断晚，负 = 比模型判断早
const fmtSignedSec = (value) => (value == null ? '—' : `${value > 0 ? '+' : ''}${Number(value).toFixed(1)}s`)
const gapClass = (value) => (value == null ? '' : (value < 0 ? 'diagnosis__bp-early' : 'diagnosis__bp-late'))
const bpTagType = (status) =>
  ({ 一致: 'success', 落差: 'warning' }[status] || 'info')

const verdictTagType = (verdict) =>
  ({ 跑量优质: 'success', 低效: 'danger', 亏损观察: 'warning', 观察: 'info' }[verdict] || 'info')

const verdictSummary = (summary) =>
  Object.entries(summary)
    .map(([key, count]) => `${key} ${count}`)
    .join(' / ')

const deltaText = (delta, kind) => {
  if (delta === null || delta === undefined) return '环比 —'
  if (kind === 'int') return `环比 ${delta > 0 ? '+' : ''}${delta} 条`
  return `环比 ${delta >= 0 ? '+' : ''}${(delta * 100).toFixed(1)}%`
}

const deltaClass = (delta) => {
  if (delta === null || delta === undefined || delta === 0) return ''
  return delta > 0 ? 'is-up' : 'is-down'
}

const wowCards = (section) => {
  const wow = section.wow || {}
  const cur = wow.current || {}
  const deltas = wow.deltas || {}
  return [
    {
      label: '有效素材',
      value: cur.materials ?? '—',
      delta: deltas.materials,
      deltaText: deltaText(deltas.materials, 'int'),
    },
    {
      label: '消耗',
      value: money(cur.cost),
      delta: deltas.cost,
      deltaText: deltaText(deltas.cost),
    },
    {
      label: NET_SETTLE_ROI_LABEL,
      value: cur.roi != null ? cur.roi.toFixed(2) : '—',
      delta: deltas.roi,
      deltaText: deltaText(deltas.roi),
    },
    {
      label: '加权 1h 退款率',
      value: pct(cur.refundRate),
      delta: deltas.refundRate,
      deltaText: deltaText(deltas.refundRate),
    },
  ]
}

const mixGroups = (section) => {
  const mix = section.typeMix || {}
  return [
    { label: '时长', buckets: mix.durationBuckets || [] },
    { label: '挂车', buckets: mix.attachedBuckets || [] },
    { label: '选题 TOP5', buckets: mix.topicBuckets || [] },
  ].filter((group) => group.buckets.length)
}

const audienceRows = (section, key = '') => {
  const audience = section.audience || {}
  const fmt = (items) =>
    (items || []).map((item) => `${item.label}（${pct(item.costShare)}）`).join('、') || '—'
  const isLive = key === 'live'
  const rows = [{ label: '内容形态', value: fmt(audience.forms?.length ? audience.forms : audience.contentTypes) }]
  if (isLive) {
    rows.push({ label: '进房理由', value: fmt(audience.entryReasons) })
  } else {
    rows.push({ label: '购买断点', value: fmt(audience.breakPoints) })
  }
  rows.push(
    { label: '主导动能', value: fmt(audience.dynamics) },
    { label: '人群画像', value: fmt(audience.audienceLabels) },
    { label: '年龄段', value: fmt(audience.ageRanges) },
    { label: '消费层级', value: fmt(audience.consumptionLevels) },
  )
  return rows
}

const insightProgress = (section) => {
  const audience = section.audience || {}
  if (!audience.total) return ''
  if (!audience.covered) return `拉片 0/${audience.total}`
  if (audience.covered < audience.total) return `拉片 ${audience.covered}/${audience.total}`
  return ''
}

const load = async () => {
  loading.value = true
  errorMessage.value = ''
  try {
    const params = {
      advertiserIds: accountStore.isAll ? 'all' : accountStore.currentAccountId,
    }
    if (weekStart.value) params.weekStart = weekStart.value
    const data = await fetchMaterialDiagnosis(params, { silent: true })
    diagnosis.value = data
    sections.value = data.sections || {}
    weekOptions.value = data.weeks || []
    llmConfigured.value = !!data.llm?.configured
    llmModel.value = data.llm?.model || ''
    if (!weekStart.value && data.week?.start) weekStart.value = data.week.start
    if (!sections.value[activeSection.value]?.materials?.length) {
      const fallback = Object.entries(sections.value).find(
        ([, section]) => section.materials?.length,
      )
      if (fallback) activeSection.value = fallback[0]
    }
  } catch (error) {
    sections.value = {}
    errorMessage.value = `诊断失败：${describeApiError(error)}`
  } finally {
    loading.value = false
  }
}

const runAnalysis = async () => {
  if (!diagnosis.value?.week?.start) return
  analyzing.value = true
  try {
    const result = await analyzeDiagnosisMaterials({
      weekStart: diagnosis.value.week.start,
      section: activeSection.value,
      limit: 10,
      pro: false,
    })
    if (result.queued) {
      ElMessage.success(`已入队 ${result.queued} 条拉片（模型 ${llmModel.value}），后台执行中，完成后人群卡自动出数`)
      pollInsights(6)
    } else {
      ElMessage.warning(result.note || '没有可拉片的素材')
    }
  } catch (error) {
    ElMessage.error(`拉片入队失败：${describeApiError(error)}`)
  } finally {
    analyzing.value = false
  }
}

// 拉片是后台线程：每 10 秒问一次结论数，最多 6 轮，出结论就重载诊断
let pollTimer = null
const pollInsights = (rounds) => {
  if (pollTimer) clearTimeout(pollTimer)
  if (rounds <= 0) return
  pollTimer = setTimeout(async () => {
    try {
      const data = await fetchDiagnosisInsights(
        { weekStart: diagnosis.value?.week?.start },
        { silent: true },
      )
      if ((data.items || []).some((item) => item.status !== 'pending')) {
        await load()
        return
      }
    } catch (error) {
      // 轮询失败不打断，下一轮再试
    }
    pollInsights(rounds - 1)
  }, 10 * 1000)
}

const exportReport = async (kind) => {
  exporting.value = true
  try {
    const params = {
      advertiserIds: accountStore.isAll ? 'all' : accountStore.currentAccountId,
    }
    let filename
    if (kind === 'month') {
      params.kind = 'month'
      params.month = (diagnosis.value?.week?.end || new Date().toISOString().slice(0, 10)).slice(0, 7)
      filename = `素材诊断月报_${params.month}.html`
    } else {
      params.kind = 'week'
      if (diagnosis.value?.week?.start) params.weekStart = diagnosis.value.week.start
      filename = `素材诊断周报_${diagnosis.value?.week?.start || ''}.html`
    }
    const blob = await fetchDiagnosisReport(params)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.click()
    URL.revokeObjectURL(url)
    ElMessage.success('报告已导出（自包含 HTML，可直接发送或归档）')
  } catch (error) {
    ElMessage.error(`导出失败：${describeApiError(error)}`)
  } finally {
    exporting.value = false
  }
}

watch(
  [() => accountStore.currentAccountId],
  () => {
    // 换账户回到默认周（上一个完整自然周）
    weekStart.value = ''
    load()
  },
  { immediate: true },
)
</script>

<style scoped>
.diagnosis {
  margin-bottom: 16px;
  overflow: hidden;
}

.diagnosis__head {
  flex-wrap: wrap;
}

.diagnosis__title {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.diagnosis__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.diagnosis__note {
  font-size: 12px;
}

.diagnosis__error {
  margin: 0 16px 8px;
}

.diagnosis__badge {
  margin-left: 4px;
}

.diagnosis__cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
  padding: 12px 16px 0;
}

.diagnosis__card {
  border: 1px solid var(--qc-line);
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--qc-bg-soft, #f8fafc);
}

.diagnosis__card-k {
  font-size: 11px;
  color: var(--qc-ink-3);
}

.diagnosis__card-v {
  font-size: 17px;
  font-weight: 600;
  margin-top: 3px;
}

.diagnosis__card-delta {
  font-size: 11px;
  color: var(--qc-ink-3);
  margin-top: 2px;
}

.diagnosis__card-delta.is-up {
  color: var(--el-color-success);
}

.diagnosis__card-delta.is-down {
  color: var(--el-color-danger);
}

.diagnosis__insights {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 8px;
  padding: 10px 16px 0;
}

.diagnosis__insight {
  border: 1px solid var(--qc-line);
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--qc-bg-soft, #f8fafc);
}

.diagnosis__insight-title {
  font-size: 12.5px;
  font-weight: 600;
  margin-bottom: 4px;
}

.diagnosis__insight-detail {
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--qc-ink-2, #475569);
}

.diagnosis__benchmark {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  padding: 10px 16px;
  font-size: 11.5px;
  color: var(--qc-ink-2, #475569);
}

.diagnosis__new {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  align-items: center;
  margin: 0 16px 10px;
  padding: 9px 12px;
  border: 1px dashed var(--el-color-primary-light-5);
  border-radius: 8px;
  font-size: 12px;
  background: var(--el-color-primary-light-9);
}

.diagnosis__new-title {
  font-weight: 600;
}

.diagnosis__mix {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
  margin: 0 16px 10px;
}

.diagnosis__mix-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 6px;
}

.diagnosis__mix-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
  border: 1px solid var(--qc-line);
}

.diagnosis__mix-table th {
  background: var(--qc-bg-soft, #f8fafc);
  color: var(--qc-ink-3);
  font-weight: 500;
  padding: 5px 8px;
  text-align: left;
}

.diagnosis__mix-table td {
  padding: 5px 8px;
  border-top: 1px solid var(--qc-line);
}

.diagnosis__mix-table .num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.diagnosis__new-count {
  color: var(--el-color-primary);
  font-weight: 600;
}

.diagnosis__audience {
  margin: 0 16px 10px;
  padding: 9px 12px;
  border: 1px solid var(--qc-line);
  border-radius: 8px;
  font-size: 12px;
}

.diagnosis__audience-empty {
  margin: 2px 0;
  color: var(--qc-ink-3);
  font-size: 11.5px;
}

.diagnosis__audience-note {
  margin: 2px 0 8px;
  color: var(--qc-ink-2, #475569);
  font-size: 11.5px;
}

.diagnosis__audience-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 6px 16px;
}

.diagnosis__audience-item {
  display: flex;
  gap: 8px;
  line-height: 1.6;
}

.diagnosis__audience-k {
  color: var(--qc-ink-3);
  white-space: nowrap;
}

.diagnosis__audience-v {
  color: var(--qc-ink-1, #1f2937);
}

.diagnosis__table {
  margin: 0 16px;
  width: calc(100% - 32px);
}

.diagnosis__name {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
}

.diagnosis__meta {
  font-size: 10px;
  color: var(--qc-ink-3);
}

.mono {
  font-family: var(--qc-font-mono, ui-monospace, monospace);
}

.muted {
  color: var(--qc-ink-3);
}

.diagnosis__refund-high {
  color: var(--el-color-danger);
  font-weight: 600;
}

/* 千川留存曲线块 */
.diagnosis__retention {
  margin: 8px 0 12px;
}

.diagnosis__retention-overall {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin: 4px 0 8px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.diagnosis__retention-overall b {
  font-weight: 600;
}

.diagnosis__hint {
  margin-left: 4px;
  font-size: 11px;
  color: var(--qc-ink-3);
  border-bottom: 1px dashed var(--qc-ink-3);
  cursor: help;
}

/* 拉片断点 vs 千川播放曲线对照块 */
.diagnosis__bp {
  margin: 8px 0 12px;
}

.diagnosis__bp-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin: 4px 0 6px;
  font-size: 12px;
  color: var(--qc-ink-2);
}

.diagnosis__bp-form {
  margin-bottom: 8px;
}

.diagnosis__bp-small {
  margin-left: 4px;
  font-size: 10px;
  color: var(--qc-ink-3);
}

.diagnosis__bp-early {
  color: var(--el-color-danger);
  font-weight: 600;
}

.diagnosis__bp-late {
  color: var(--el-color-success);
  font-weight: 600;
}

.diagnosis__bp-table {
  margin: 0;
  width: 100%;
}

.diagnosis__attached {
  color: var(--el-color-success);
  font-weight: 600;
}

.diagnosis__topic {
  margin-right: 4px;
  margin-bottom: 2px;
}

.diagnosis__issues {
  font-size: 11.5px;
  line-height: 1.6;
}

.diagnosis__issue {
  color: var(--qc-ink-2, #475569);
}

.diagnosis__good {
  color: var(--el-color-success);
}

.diagnosis__issue-dot {
  margin-right: 4px;
}

.diagnosis__tip {
  margin: 0;
  padding: 10px 16px 14px;
  font-size: 11px;
  line-height: 1.6;
  color: var(--qc-ink-3);
}
</style>
