<template>
  <div class="hscroll">
    <div
      v-show="hasOverflow"
      ref="topRef"
      class="hscroll__bar"
      @scroll="syncFromTop"
    >
      <div class="hscroll__spacer" :style="{ width: `${contentWidth}px` }" />
    </div>
    <div ref="bodyRef" class="hscroll__body" @scroll="syncFromBody">
      <div ref="innerRef" class="hscroll__inner" :style="{ minWidth: `${minWidth}px` }">
        <slot />
      </div>
    </div>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps({
  minWidth: { type: Number, default: 1280 },
})

const topRef = ref(null)
const bodyRef = ref(null)
const innerRef = ref(null)
const contentWidth = ref(props.minWidth)
const hasOverflow = ref(false)
let observer = null
let syncing = false

const measure = () => {
  const inner = innerRef.value
  const body = bodyRef.value
  if (!inner || !body) return
  contentWidth.value = Math.max(inner.scrollWidth, props.minWidth)
  hasOverflow.value = contentWidth.value > body.clientWidth + 1
}

const syncFromTop = () => {
  if (syncing || !topRef.value || !bodyRef.value) return
  syncing = true
  bodyRef.value.scrollLeft = topRef.value.scrollLeft
  syncing = false
}

const syncFromBody = () => {
  if (syncing || !topRef.value || !bodyRef.value) return
  syncing = true
  topRef.value.scrollLeft = bodyRef.value.scrollLeft
  syncing = false
}

onMounted(() => {
  measure()
  if (!('ResizeObserver' in window)) return
  observer = new ResizeObserver(measure)
  if (innerRef.value) observer.observe(innerRef.value)
  if (bodyRef.value) observer.observe(bodyRef.value)
})

onBeforeUnmount(() => {
  observer?.disconnect()
  observer = null
})
</script>

<style scoped>
.hscroll {
  width: 100%;
  min-width: 0;
}

.hscroll__bar {
  height: 12px;
  overflow-x: auto;
  overflow-y: hidden;
  margin-bottom: 4px;
}

.hscroll__spacer {
  height: 1px;
}

.hscroll__body {
  overflow-x: auto;
}

.hscroll__inner {
  width: 100%;
}
</style>
