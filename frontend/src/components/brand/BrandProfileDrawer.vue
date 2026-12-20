<template>
  <el-drawer
    :model-value="modelValue"
    :title="`编辑品牌画像${brand?.name ? ` · ${brand.name}` : ''}`"
    size="880px"
    @update:model-value="emit('update:modelValue', $event)"
    @open="syncForm"
  >
    <el-alert
      v-if="formError"
      class="drawer-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="formError"
    >
      <template #default>
        <span>{{ formError }}</span>
        <el-button v-if="conflict" link type="primary" @click="handleReload">关闭并刷新</el-button>
      </template>
    </el-alert>

    <el-alert
      v-if="missingSections.length"
      class="drawer-alert"
      type="info"
      :closable="false"
      show-icon
      title="「标记已确认」前四段标题与内容都必须非空"
      :description="`当前缺少：${missingSections.join('、')}。可先保存草稿，补齐后再确认。`"
    />

    <p class="drawer-note">
      正文按原文录入即可：换行与「- 」要点会原样保存，服务端只去首尾空白，不改写措辞。
    </p>

    <div class="profile-form">
      <section v-for="item in SECTIONS" :key="item.key" class="profile-form__block">
        <div class="profile-form__head">
          <el-input v-model="form[item.key].title" size="small" maxlength="40" class="profile-form__title" />
          <span class="profile-form__count mono muted">
            {{ lineCount(form[item.key].content) }} 行 ·
            {{ (form[item.key].content || '').length }} 字
          </span>
        </div>
        <el-input
          v-model="form[item.key].content"
          type="textarea"
          :autosize="{ minRows: 6, maxRows: 14 }"
          :placeholder="`${item.label}原文，\\n 分段，保留 - 要点`"
        />
        <p v-if="!form[item.key].content.trim()" class="profile-form__missing">
          该段为空，保存草稿允许；标记已确认前必须补齐。
        </p>
      </section>
    </div>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button :loading="savingStatus === 'draft'" :disabled="Boolean(savingStatus)" @click="save('draft')">
        保存草稿
      </el-button>
      <el-button
        type="primary"
        :loading="savingStatus === 'confirmed'"
        :disabled="Boolean(savingStatus) || missingSections.length > 0"
        @click="save('confirmed')"
      >
        标记已确认
      </el-button>
    </template>
  </el-drawer>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { brandErrorText, updateBrandProfile } from '@/api/modules/brand'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  brand: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue', 'saved', 'reload'])

// 键名与后端保持一致，不做驼峰转换（设计稿 §4.1）
const SECTIONS = [
  { key: 'audience', label: '基础人群画像' },
  { key: 'positioning', label: '品牌定位' },
  { key: 'tone', label: '品牌调性' },
  { key: 'target_customer', label: '目标客户' },
]

const form = reactive({
  audience: { title: '', content: '' },
  positioning: { title: '', content: '' },
  tone: { title: '', content: '' },
  target_customer: { title: '', content: '' },
})
const savingStatus = ref('')
const formError = ref('')
const conflict = ref(false)

const missingSections = computed(() =>
  SECTIONS.filter(
    (item) => !form[item.key].title.trim() || !form[item.key].content.trim(),
  ).map((item) => item.label),
)

const lineCount = (content) => (content ? String(content).split('\n').length : 0)

const syncForm = () => {
  formError.value = ''
  conflict.value = false
  const profile = props.brand?.profile || {}
  for (const item of SECTIONS) {
    const segment = profile[item.key] || {}
    form[item.key].title = segment.title || item.label
    form[item.key].content = segment.content || ''
  }
}

const save = async (status) => {
  if (status === 'confirmed' && missingSections.value.length) {
    ElMessage.warning(`请先补齐：${missingSections.value.join('、')}`)
    return
  }
  formError.value = ''
  conflict.value = false
  savingStatus.value = status
  try {
    const payload = {
      // 乐观锁：与打开抽屉时的画像更新时间比对，不一致由后端返回 409
      profileUpdatedAt: props.brand?.profileUpdatedAt ?? null,
      profileStatus: status,
      profile: Object.fromEntries(
        SECTIONS.map((item) => [
          item.key,
          { title: form[item.key].title.trim(), content: form[item.key].content },
        ]),
      ),
    }
    await updateBrandProfile(props.brand.id, payload)
    ElMessage.success(status === 'confirmed' ? '画像已标记为已确认' : '画像草稿已保存')
    emit('update:modelValue', false)
    emit('saved')
  } catch (error) {
    const code = error?.response?.data?.code
    if (error?.response?.status === 409 && code === 'PROFILE_VERSION_CONFLICT') {
      conflict.value = true
      formError.value = '画像已被他人修改，当前编辑内容未保存；请关闭并刷新后重试。'
    } else {
      formError.value = brandErrorText(error)
    }
  } finally {
    savingStatus.value = ''
  }
}

const handleReload = () => {
  emit('update:modelValue', false)
  emit('reload')
}
</script>

<style scoped>
.drawer-alert {
  margin-bottom: 12px;
}

.drawer-note {
  margin: 0 0 12px;
  font-size: 12px;
  color: var(--qc-ink-3);
}

.profile-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.profile-form__block {
  border: 1px solid var(--qc-line);
  border-radius: var(--qc-radius);
  padding: 10px 12px 12px;
  background: var(--qc-card);
  min-width: 0;
}

.profile-form__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.profile-form__title {
  max-width: 200px;
}

.profile-form__count {
  white-space: nowrap;
}

.profile-form__missing {
  margin: 6px 0 0;
  font-size: 11.5px;
  color: var(--qc-warning);
}

@media (max-width: 900px) {
  .profile-form {
    grid-template-columns: 1fr;
  }
}
</style>
