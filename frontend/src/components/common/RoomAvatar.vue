<template>
  <span class="room-avatar" :class="`room-avatar--${size}`" :title="name || '直播间头像'">
    <!-- 首字占位常驻底层：图片只有 onload 成功后才淡入，
         任何取不到 / 403 / 非图片地址都不会露出裂图图标 -->
    <span class="room-avatar__fallback">
      {{ initial }}
    </span>
    <img
      v-if="resolvedSrc && !failed"
      class="room-avatar__img"
      :class="{ 'is-loaded': loaded }"
      :src="resolvedSrc"
      :alt="name || '直播间头像'"
      referrerpolicy="no-referrer"
      @load="loaded = true"
      @error="handleError"
    />
  </span>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  src: { type: String, default: '' },
  name: { type: String, default: '' },
  size: { type: String, default: 'md' }, // sm=24px, md=32px
})

const failed = ref(false)
const loaded = ref(false)
const initial = computed(() => String(props.name || '').trim().slice(0, 1) || '直')

// 只接受真正可当图片用的地址：空串、room_id、被截断/转义的 JSON 一律不渲染 <img>
const resolvedSrc = computed(() => {
  const raw = String(props.src || '').trim()
  if (!raw) return ''
  if (raw.startsWith('//')) return `${window.location.protocol}${raw}`
  if (/^https?:\/\//i.test(raw) || raw.startsWith('/') || raw.startsWith('data:image/')) {
    return raw
  }
  return ''
})

const handleError = () => {
  failed.value = true
  loaded.value = false
}

watch(
  () => props.src,
  () => {
    failed.value = false
    loaded.value = false
  },
)
</script>

<style scoped>
.room-avatar {
  position: relative;
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  border-radius: 8px;
  background: var(--qc-bg-soft);
  color: var(--qc-ink-2);
  font-weight: 600;
  line-height: 1;
}

.room-avatar--sm {
  width: 24px;
  height: 24px;
  font-size: 11px;
}

.room-avatar--md {
  width: 32px;
  height: 32px;
  font-size: 13px;
}

.room-avatar__img {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  opacity: 0;
  transition: opacity 0.15s ease;
}

.room-avatar__img.is-loaded {
  opacity: 1;
}

.room-avatar__fallback {
  user-select: none;
}
</style>
