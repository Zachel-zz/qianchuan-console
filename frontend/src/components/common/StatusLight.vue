<template>
  <span class="status" :class="[`status--${tone}`, { 'status--strong': strong }]">
    <i class="status__led" aria-hidden="true"></i>
    <span class="status__text"><slot>{{ label }}</slot></span>
  </span>
</template>

<script setup>
defineProps({
  // ok / warn / crit / off / neutral
  tone: { type: String, default: 'neutral' },
  label: { type: String, default: '' },
  strong: { type: Boolean, default: false },
})
</script>

<style scoped>
.status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--qc-ink-2);
  white-space: nowrap;
}

.status__led {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #a8b1b7;
  flex: none;
}

.status--strong {
  font-weight: 600;
  color: var(--qc-ink);
}

.status--ok .status__led {
  background: var(--qc-success);
}

.status--warn .status__led {
  background: var(--qc-warning);
}

.status--crit .status__led {
  background: var(--qc-danger);
}

.status--crit {
  color: var(--qc-danger);
}

.status--off .status__led {
  background: #a8b1b7;
}
</style>
