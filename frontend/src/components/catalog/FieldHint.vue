<template>
  <el-tooltip
    v-if="content"
    :content="content"
    placement="top"
    effect="dark"
    :show-after="180"
  >
    <span class="field-hint"><slot>{{ label }}</slot></span>
  </el-tooltip>
  <span v-else class="field-hint"><slot>{{ label }}</slot></span>
</template>

<script setup>
defineProps({
  content: { type: String, default: '' },
  label: { type: String, default: '' },
})
</script>

<style scoped>
.field-hint {
  border-bottom: 1px dashed var(--qc-ink-4);
  cursor: help;
  line-height: 1.4;
}
</style>
