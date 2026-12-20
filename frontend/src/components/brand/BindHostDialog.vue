<template>
  <el-dialog
    :model-value="modelValue"
    title="绑定主播"
    width="520px"
    @update:model-value="emit('update:modelValue', $event)"
    @open="syncForm"
  >
    <el-alert
      v-if="dialogError"
      class="dialog-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="dialogError"
    />

    <el-form ref="formRef" :model="form" :rules="rules" label-width="88px">
      <el-form-item label="抖音号" prop="awemeId">
        <el-select v-model="form.awemeId" placeholder="选择抖音号" style="width: 100%">
          <el-option
            v-for="aweme in awemes"
            :key="aweme.awemeId"
            :label="aweme.nickname || `抖音号 ${aweme.awemeId}`"
            :value="aweme.awemeId"
          />
        </el-select>
        <p v-if="!awemes.length" class="dialog-hint dialog-hint--inline">
          暂无抖音号，请先在「抖音号」区同步或绑定。
        </p>
      </el-form-item>

      <el-form-item label="主播来源">
        <el-radio-group v-model="form.mode" size="small">
          <el-radio value="existing">从主播台账选择</el-radio>
          <el-radio value="create">新建主播</el-radio>
        </el-radio-group>
      </el-form-item>

      <template v-if="form.mode === 'existing'">
        <el-form-item label="选择主播" prop="hostId">
          <el-select v-model="form.hostId" filterable placeholder="搜索主播昵称 / host_id" style="width: 100%">
            <el-option
              v-for="host in hosts"
              :key="host.hostId"
              :label="hostLabel(host)"
              :value="host.hostId"
              :disabled="boundHostIds.includes(host.hostId)"
            />
          </el-select>
        </el-form-item>
      </template>

      <template v-else>
        <el-form-item label="主播 ID" prop="newHostId">
          <el-input v-model="form.newHostId" maxlength="64" placeholder="host_id，全局唯一，如 host_zhangsan" />
        </el-form-item>
        <el-form-item label="主播昵称" prop="newHostName">
          <el-input v-model="form.newHostName" maxlength="64" placeholder="用于排班与录屏匹配" />
        </el-form-item>
        <el-form-item label="别名">
          <el-input v-model="form.aliases" placeholder="多个别名用逗号分隔，可留空" />
        </el-form-item>
      </template>

      <el-form-item label="主主播">
        <el-switch v-model="form.isPrimary" />
        <span class="dialog-hint dialog-hint--inline">同一抖音号仅一人为主，设为更正后其他人自动取消</span>
      </el-form-item>
    </el-form>

    <p class="dialog-note">
      绑定只新增「主播 × 抖音号」关系；主播台账、排班与录屏匹配均不受影响。
    </p>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" :disabled="!awemes.length" @click="submit">
        绑定
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { bindAwemeHost, brandErrorText } from '@/api/modules/brand'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  brandId: { type: [Number, String], required: true },
  awemes: { type: Array, default: () => [] },
  defaultAwemeId: { type: String, default: '' },
  // live_host 台账列表（GET /live-hosts）
  hosts: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue', 'saved'])

const formRef = ref(null)
const submitting = ref(false)
const dialogError = ref('')
const form = reactive({
  awemeId: '',
  mode: 'existing',
  hostId: '',
  newHostId: '',
  newHostName: '',
  aliases: '',
  isPrimary: false,
})

const selectedAweme = computed(() =>
  props.awemes.find((aweme) => aweme.awemeId === form.awemeId),
)

// 已绑定到当前抖音号的主播：直接禁用选项，提示「已绑定」而不是等后端报错
const boundHostIds = computed(() =>
  (selectedAweme.value?.hosts || []).map((host) => host.hostId),
)

const hostLabel = (host) => {
  const base = `${host.name || host.hostId}（${host.hostId}）`
  if (boundHostIds.value.includes(host.hostId)) return `${base} · 已绑定`
  return host.enabled === false ? `${base} · 台账停用` : base
}

const rules = {
  awemeId: [{ required: true, message: '请选择抖音号', trigger: 'change' }],
  hostId: [{ required: true, message: '请选择主播', trigger: 'change' }],
  newHostId: [{ required: true, message: '请输入 host_id', trigger: 'blur' }],
  newHostName: [{ required: true, message: '请输入主播昵称', trigger: 'blur' }],
}

const syncForm = () => {
  dialogError.value = ''
  form.awemeId =
    props.defaultAwemeId || (props.awemes.length === 1 ? props.awemes[0].awemeId : '')
  form.mode = 'existing'
  form.hostId = ''
  form.newHostId = ''
  form.newHostName = ''
  form.aliases = ''
  form.isPrimary = false
  formRef.value?.clearValidate()
}

// 切换抖音号后，已选的「已绑定」主播需要重新校验
watch(
  () => form.awemeId,
  () => {
    if (form.hostId && boundHostIds.value.includes(form.hostId)) form.hostId = ''
  },
)

const submit = async () => {
  dialogError.value = ''
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  submitting.value = true
  try {
    const payload =
      form.mode === 'existing'
        ? { hostId: form.hostId, isPrimary: form.isPrimary }
        : {
            host: {
              hostId: form.newHostId.trim(),
              name: form.newHostName.trim(),
              aliases: form.aliases
                .split(/[,，;；\s]+/)
                .map((item) => item.trim())
                .filter(Boolean),
            },
            isPrimary: form.isPrimary,
          }
    await bindAwemeHost(props.brandId, form.awemeId, payload)
    ElMessage.success('主播已绑定到抖音号')
    emit('update:modelValue', false)
    emit('saved')
  } catch (error) {
    dialogError.value = brandErrorText(error)
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.dialog-alert {
  margin-bottom: 12px;
}

.dialog-hint {
  margin: -2px 0 0 88px;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--qc-ink-3);
}

.dialog-hint--inline {
  margin: 0 0 0 8px;
}

.dialog-note {
  margin: 4px 0 0;
  font-size: 11.5px;
  line-height: 17px;
  color: var(--qc-ink-3);
}
</style>
