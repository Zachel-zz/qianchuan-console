<template>
  <div ref="hostRef" class="mcover" :style="boxStyle">
    <img v-if="src" :src="src" class="mcover__img" alt="" @error="handleError" />
    <span v-else-if="failed" class="mcover__text">无封面</span>
    <span v-else class="mcover__loading" />
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { fetchMaterialCover } from '@/api/modules/ops'

// 同一素材在多个列表里共用一份 blob URL，最多保留 300 条
const coverCache = new Map()
const pendingLoads = new Map()
const MAX_CACHE = 300

const props = defineProps({
  advertiserId: { type: String, default: '' },
  materialId: { type: String, default: '' },
  size: { type: Number, default: 40 },
  radius: { type: Number, default: 6 },
  // 展开区内的封面直接加载，不等 IntersectionObserver（展开行可能整块在首屏外）
  eager: { type: Boolean, default: false },
})

const src = ref('')
const failed = ref(false)
const hostRef = ref(null)
let observer = null
let active = true

const boxStyle = {
  width: `${props.size}px`,
  height: `${props.size}px`,
  borderRadius: `${props.radius}px`,
}

const validId = () => /^\d+$/.test(String(props.materialId || ''))

const remember = (key, url) => {
  coverCache.set(key, url)
  if (coverCache.size > MAX_CACHE) {
    const [oldKey, oldUrl] = coverCache.entries().next().value
    URL.revokeObjectURL(oldUrl)
    coverCache.delete(oldKey)
  }
}

const load = async () => {
  if (!props.advertiserId || !validId()) {
    failed.value = true
    return
  }
  const key = `${props.advertiserId}:${props.materialId}`
  const cached = coverCache.get(key)
  if (cached) {
    src.value = cached
    return
  }
  try {
    let task = pendingLoads.get(key)
    if (!task) {
      task = fetchMaterialCover({
        advertiserId: props.advertiserId,
        materialId: String(props.materialId),
      }).then((blob) => {
        const url = URL.createObjectURL(blob)
        remember(key, url)
        return url
      })
      pendingLoads.set(key, task)
      task.then(
        () => {},
        () => {},
      ).finally(() => pendingLoads.delete(key))
    }
    const url = await task
    if (active && url) src.value = url
  } catch (error) {
    if (active) failed.value = true
  }
}

const handleError = () => {
  src.value = ''
  failed.value = true
}

const observe = () => {
  if (observer) {
    observer.disconnect()
    observer = null
  }
  if (props.eager || !('IntersectionObserver' in window)) {
    load()
    return
  }
  observer = new IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        observer?.disconnect()
        observer = null
        load()
      }
    },
    { rootMargin: '120px' },
  )
  if (hostRef.value) observer.observe(hostRef.value)
  else load()
}

const reset = () => {
  src.value = ''
  failed.value = false
  observe()
}

onMounted(observe)
onBeforeUnmount(() => {
  active = false
  observer?.disconnect()
  observer = null
})
watch(() => [props.advertiserId, props.materialId], reset)
</script>

<style scoped>
.mcover {
  position: relative;
  flex: none;
  overflow: hidden;
  background: #f4f5f7;
}

.mcover__img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.mcover__text {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  color: var(--qc-ink-3);
}

.mcover__loading {
  position: absolute;
  inset: 0;
  background: linear-gradient(90deg, #f4f5f7 25%, #eceef1 37%, #f4f5f7 63%);
  background-size: 400% 100%;
  animation: mcover-shimmer 1.4s ease infinite;
}

@keyframes mcover-shimmer {
  0% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0 50%;
  }
}
</style>
