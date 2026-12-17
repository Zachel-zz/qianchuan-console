<template>
  <div ref="hostRef" class="pcover" :style="boxStyle">
    <img v-if="src" :src="src" class="pcover__img" alt="" @error="handleError" />
    <span v-else-if="failed" class="pcover__empty" />
    <span v-else class="pcover__loading" />
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

import { fetchProductCover } from '@/api/modules/ops'

// 同一商品在商品库 / 商品视图 / 选品弹窗共用一份 blob URL，最多保留 300 条
const coverCache = new Map()
const pendingLoads = new Map()
const MAX_CACHE = 300

const props = defineProps({
  advertiserId: { type: [String, Number], default: '' },
  productId: { type: [String, Number], default: '' },
  size: { type: Number, default: 38 },
  radius: { type: Number, default: 3 },
  // 展开行内的缩略图直接加载，不等 IntersectionObserver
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

const validId = (value) => /^\d+$/.test(String(value || ''))

const remember = (key, url) => {
  coverCache.set(key, url)
  if (coverCache.size > MAX_CACHE) {
    const [oldKey, oldUrl] = coverCache.entries().next().value
    URL.revokeObjectURL(oldUrl)
    coverCache.delete(oldKey)
  }
}

const load = async () => {
  if (!validId(props.advertiserId) || !validId(props.productId)) {
    failed.value = true
    return
  }
  const key = `${props.advertiserId}:${props.productId}`
  const cached = coverCache.get(key)
  if (cached) {
    src.value = cached
    return
  }
  try {
    let task = pendingLoads.get(key)
    if (!task) {
      task = fetchProductCover({
        advertiserId: String(props.advertiserId),
        productId: String(props.productId),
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
watch(() => [props.advertiserId, props.productId], reset)
</script>

<style scoped>
.pcover {
  position: relative;
  flex: none;
  overflow: hidden;
  background: var(--qc-bg-soft);
}

.pcover__img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.pcover__loading {
  position: absolute;
  inset: 0;
  background: linear-gradient(90deg, #eef1f2 25%, #e5e9ea 37%, #eef1f2 63%);
  background-size: 400% 100%;
  animation: pcover-shimmer 1.4s ease infinite;
}

.pcover__empty {
  position: absolute;
  inset: 0;
}

@keyframes pcover-shimmer {
  0% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0 50%;
  }
}
</style>
