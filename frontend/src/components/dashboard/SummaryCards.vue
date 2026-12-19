<template>
  <div class="summary">
    <article
      v-for="card in cards"
      :key="card.key"
      class="summary__card"
      :class="[`summary__card--${card.tone}`, { 'summary__card--alert': card.tone === 'danger' && Number(card.value) > 0 }]"
    >
      <div class="summary__top">
        <span class="summary__label">{{ card.label }}</span>
        <el-icon class="summary__icon"><component :is="card.icon" /></el-icon>
      </div>
      <div class="summary__value num">
        <span v-if="card.prefix" class="summary__prefix">{{ card.prefix }}</span>
        {{ card.value }}
        <span v-if="card.suffix" class="summary__suffix">{{ card.suffix }}</span>
      </div>
      <div class="summary__foot" :title="card.hint">{{ card.hint }}</div>
    </article>
  </div>
</template>

<script setup>
import { computed } from 'vue'

import { PROMOTION_SCOPE_LABEL } from '@/constants'
import { NET_SETTLE_ROI_LABEL, OVERALL_COST_LABEL, PAY_ROI_LABEL } from '@/constants/metricMeta'
import { formatMoney, formatMoneyOrDash, formatPercentValue, formatRoiOrDash } from '@/utils/format'

const props = defineProps({
  summary: { type: Object, default: () => ({}) },
  view: { type: String, default: 'live' },
})

const cards = computed(() => {
  const summary = props.summary || {}
  const isTotal = props.view === 'total'
  const scopeLabel = PROMOTION_SCOPE_LABEL[props.view] || '直播全域'
  const brandReady = summary.costBrand !== null && summary.costBrand !== undefined
  const list = [
    {
      key: 'cost',
      // 转乘方后统一用综合成本（含达人佣金）；合计视图再叠加品牌投放
      label: isTotal ? `账户${OVERALL_COST_LABEL}` : OVERALL_COST_LABEL,
      prefix: '¥',
      value: isTotal ? formatMoneyOrDash(summary.costAccountTotal) : formatMoney(summary.cost),
      hint: isTotal
        ? brandReady
          ? `综合成本含达人佣金 · 乘方计划 ¥${formatMoney(summary.costTotal)} + 品牌投放 ¥${formatMoney(summary.costBrand)}`
          : `综合成本含达人佣金 · 乘方计划 ¥${formatMoney(summary.costTotal)} · 品牌投放暂不可用`
        : `${scopeLabel}口径 · 综合成本含达人佣金 · 覆盖 ${summary.hasDataCount || 0} 个有数据账户`,
      icon: 'Coin',
      tone: 'primary',
    },
    {
      key: 'revenue',
      label: '成交金额',
      prefix: '¥',
      value: formatMoneyOrDash(summary.revenue),
      hint: `${scopeLabel}口径 · 成交 ${summary.orderCount || 0} 单`,
      icon: 'Money',
      tone: 'success',
    },
    {
      key: 'settle',
      label: '1 小时净成交金额',
      prefix: '¥',
      value: formatMoneyOrDash(summary.settleAmount),
      hint: `1h 净成交口径 · 净成交 ${summary.settleOrderCount || 0} 单`,
      icon: 'Wallet',
      tone: 'teal',
    },
    {
      key: 'roi',
      label: NET_SETTLE_ROI_LABEL,
      value: formatRoiOrDash(summary.roi),
      // 分母为综合成本（含达人佣金），与后台「净成交综合ROI」同口径
      hint: isTotal
        ? `${scopeLabel}口径 · 净成交综合ROI（分母含达人佣金）· 品牌投放不含成交数据`
        : `${scopeLabel}口径 · 净成交综合ROI（分母含达人佣金）· ${PAY_ROI_LABEL} ${formatRoiOrDash(summary.payRoi)}（非乘方出价目标）`,
      icon: 'TrendCharts',
      tone: 'violet',
    },
    {
      key: 'refundRate',
      label: '1 小时退款率',
      // 比率 0 / 空一律显示「—」，避免把「没有退款」误读成 0.00%
      value: formatPercentValue(summary.refundRate),
      hint: `1h 退款额 ¥${formatMoneyOrDash(summary.refundAmount)} · 退款 ${summary.refundOrderCount || 0} 单`,
      icon: 'RefreshLeft',
      tone: 'warning',
    },
    {
      key: 'alerts',
      label: '异常提示',
      value: summary.alertCount || 0,
      suffix: '项',
      hint: `无权限 ${summary.noPermissionCount || 0} · 无数据 ${summary.noDataCount || 0}`,
      icon: 'Warning',
      tone: 'danger',
    },
  ]

  // 只允许在「合计」视图展示跨渠道拆分；直播 / 商品视图只看本渠道，避免串数据
  if (isTotal) {
    list.push(
      {
        key: 'live',
        label: '乘方计划 · 推直播间',
        prefix: '¥',
        value: formatMoney(summary.costLive),
        hint: '全域推广直播口径，独立于商品',
        icon: 'VideoCamera',
        tone: 'violet',
      },
      {
        key: 'product',
        label: '乘方计划 · 推商品',
        prefix: '¥',
        value: formatMoney(summary.costProduct),
        hint: '全域推广商品口径，独立于直播',
        icon: 'Goods',
        tone: 'success',
      },
      {
        key: 'brand',
        label: '品牌投放消耗',
        prefix: brandReady ? '¥' : '',
        value: brandReady ? formatMoney(summary.costBrand) : '—',
        hint: brandReady
          ? `品牌计划报表 ALL 口径 · ${summary.brandAvailableCount || 0} 个账户可用`
          : summary.brandError || '品牌投放数据暂不可用',
        icon: 'PriceTag',
        tone: 'warning',
      },
    )
  }
  return list
})
</script>

<style scoped>
/* 指标带：细线分格，去掉卡片与装饰色；颜色只留给真正需要处理的数字 */
.summary {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 14px 0;
  padding-bottom: 14px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--qc-line);
}

.summary__card {
  background: none;
  border: 0;
  border-right: 1px solid var(--qc-line);
  border-radius: 0;
  box-shadow: none;
  padding: 0 16px 0 0;
  position: relative;
}

.summary__card:last-child {
  border-right: 0;
  padding-right: 0;
}

.summary__card--primary { --card-accent: var(--qc-ink); }
.summary__card--success,
.summary__card--teal,
.summary__card--violet,
.summary__card--slate { --card-accent: var(--qc-ink-2); }
.summary__card--warning { --card-accent: var(--qc-warning); }
.summary__card--danger { --card-accent: var(--qc-danger); }

.summary__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.summary__label {
  font-size: 10.5px;
  letter-spacing: 0.04em;
  color: var(--qc-ink-3);
}

/* 图标在指标带里只是装饰，去掉；留白与字号已经足够区分六个指标 */
.summary__icon {
  display: none;
}

.summary__value {
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.03em;
  line-height: 1.1;
  color: var(--qc-ink);
}

.summary__card--alert .summary__value {
  color: var(--qc-danger);
}

.summary__prefix {
  font-size: 13px;
  font-weight: 500;
  color: var(--qc-ink-3);
  margin-right: 2px;
}

.summary__suffix {
  font-size: 11.5px;
  color: var(--qc-ink-3);
  font-weight: 400;
  margin-left: 3px;
}

.summary__foot {
  margin-top: 6px;
  font-size: 10.5px;
  color: var(--qc-ink-3);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 1500px) {
  .summary {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (max-width: 1100px) {
  .summary {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 760px) {
  .summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .summary__card {
    padding-right: 16px;
  }

  .summary__card:last-child {
    padding-right: 0;
  }
}
</style>
