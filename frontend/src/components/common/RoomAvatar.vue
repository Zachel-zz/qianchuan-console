<template>
  <span class="room-avatar" :class="`room-avatar--${size}`" :title="name || '直播间头像'">
    <img
      v-if="src && !failed"
      class="room-avatar__img"
      :src="src"
      :alt="name || '直播间头像'"
      referrerpolicy="no-referrer"
      loading="lazy"
      @error="failed = true"
    />
    <span v-else class="room-avatar__fallback">
      {{ initial }}
    </span>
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
const initial = computed(() => (props.name || '直').slice(0, 1))

watch(
  () => props.src,
  () => {
    failed.value = false
  },
)
</script>

<style scoped>
.room-avatar {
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
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.room-avatar__fallback {
  user-select: none;
}
</style>
