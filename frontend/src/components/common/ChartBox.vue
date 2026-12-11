<template>
  <div ref="containerRef" v-loading="loading" class="chart" :style="{ height }"></div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart, BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

// 只注册用到的图表与组件，避免全量 echarts 打进首屏
echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])

// 统一图表主题：与纸面同一套低饱和色、细网格、墨色文字；红色只留给异常，不做数据系列色
const PAPER_THEME = {
  color: ['#17415e', '#12795a', '#a26200', '#4e5960', '#7c5a7a', '#2f6f8f'],
  textStyle: { color: '#465159' },
  categoryAxis: {
    axisLine: { lineStyle: { color: '#dfe4e6' } },
    axisTick: { show: false },
    axisLabel: { color: '#6b757c', fontSize: 11 },
    splitLine: { show: false },
  },
  valueAxis: {
    axisLine: { show: false },
    axisTick: { show: false },
    axisLabel: { color: '#6b757c', fontSize: 11 },
    splitLine: { lineStyle: { color: '#eef1f2' } },
  },
  legend: {
    textStyle: { color: '#465159', fontSize: 11 },
  },
  tooltip: {
    backgroundColor: '#ffffff',
    borderColor: '#dfe4e6',
    borderWidth: 1,
    textStyle: { color: '#11161a', fontSize: 12 },
    extraCssText: 'box-shadow:0 4px 14px rgba(17,22,26,.08);border-radius:3px;',
  },
}

echarts.registerTheme('qc-paper', PAPER_THEME)

const props = defineProps({
  option: { type: Object, required: true },
  height: { type: String, default: '300px' },
  loading: { type: Boolean, default: false },
})

const containerRef = ref(null)
let chart = null
let observer = null

const render = () => {
  if (!chart) return
  chart.setOption(props.option, true)
}

onMounted(() => {
  chart = echarts.init(containerRef.value, 'qc-paper')
  render()
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(containerRef.value)
})

watch(() => props.option, render, { deep: true })

onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<style scoped>
.chart {
  width: 100%;
}
</style>
