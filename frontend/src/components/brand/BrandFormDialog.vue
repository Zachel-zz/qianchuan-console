<template>
  <el-dialog
    :model-value="modelValue"
    :title="isEdit ? '编辑品牌基础信息' : '新建品牌'"
    width="520px"
    @update:model-value="emit('update:modelValue', $event)"
    @open="syncForm"
  >
    <el-alert
      v-if="formError"
      class="form-alert"
      type="warning"
      :closable="false"
      show-icon
      :title="formError"
    />
    <el-form ref="formRef" :model="form" :rules="rules" label-width="86px">
      <el-form-item label="品牌编码" prop="code">
        <el-input
          v-model="form.code"
          :disabled="isEdit"
          maxlength="32"
          placeholder="唯一标识，如 keigan；创建后不可改"
        />
      </el-form-item>
      <el-form-item label="品牌名称" prop="name">
        <el-input v-model="form.name" maxlength="128" placeholder="如 KEIGAN 开间" />
      </el-form-item>
      <el-form-item label="副标题">
        <el-input
          v-model="form.subtitle"
          maxlength="160"
          placeholder="一句话描述，通常取画像「品牌定位」首句"
        />
      </el-form-item>
      <el-form-item label="品类">
        <el-select v-model="form.category" clearable placeholder="沿用行业词表" style="width: 100%">
          <el-option
            v-for="item in BRAND_CATEGORY_OPTIONS"
            :key="item.value"
            :label="item.label"
            :value="item.value"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="Logo 地址">
        <el-input v-model="form.logoUrl" maxlength="512" placeholder="留空则列表显示首字母占位" />
      </el-form-item>
      <el-form-item label="来源链接">
        <el-input v-model="form.sourceUrl" maxlength="512" placeholder="画像来源文档（只记录，不抓取）" />
      </el-form-item>
      <el-form-item label="排序">
        <el-input-number v-model="form.sortOrder" :min="0" :max="9999" controls-position="right" />
        <span class="form-hint">数字越小越靠前</span>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="submit">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { brandErrorText, createBrand, updateBrand } from '@/api/modules/brand'
import { BRAND_CATEGORY_OPTIONS } from '@/constants'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  // 传入品牌对象即编辑；null 为新建
  brand: { type: Object, default: null },
})
const emit = defineEmits(['update:modelValue', 'saved'])

const formRef = ref(null)
const submitting = ref(false)
const formError = ref('')
const form = reactive({
  code: '',
  name: '',
  subtitle: '',
  category: '',
  logoUrl: '',
  sourceUrl: '',
  sortOrder: 0,
})

const isEdit = computed(() => Boolean(props.brand?.id))

const rules = {
  code: [
    { required: true, message: '请输入品牌编码', trigger: 'blur' },
    {
      pattern: /^[a-z0-9][a-z0-9_-]*$/i,
      message: '编码只允许字母、数字、- 和 _',
      trigger: 'blur',
    },
  ],
  name: [{ required: true, message: '请输入品牌名称', trigger: 'blur' }],
}

const syncForm = () => {
  formError.value = ''
  const brand = props.brand || {}
  Object.assign(form, {
    code: brand.code || '',
    name: brand.name || '',
    subtitle: brand.subtitle || '',
    category: brand.category || '',
    logoUrl: brand.logoUrl || '',
    sourceUrl: brand.sourceUrl || '',
    sortOrder: Number(brand.sortOrder ?? 0),
  })
  formRef.value?.clearValidate()
}

const submit = async () => {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  formError.value = ''
  submitting.value = true
  try {
    const payload = {
      name: form.name.trim(),
      subtitle: form.subtitle.trim(),
      category: form.category || '',
      // logo 未提供用 null，不用空串冒充
      logoUrl: form.logoUrl.trim() || null,
      sourceUrl: form.sourceUrl.trim(),
      sortOrder: Number(form.sortOrder || 0),
    }
    if (isEdit.value) {
      await updateBrand(props.brand.id, payload)
      ElMessage.success('品牌基础信息已保存')
    } else {
      await createBrand({ ...payload, code: form.code.trim() })
      ElMessage.success('品牌已创建')
    }
    emit('update:modelValue', false)
    emit('saved')
  } catch (error) {
    // 409（编码/名称重复）直接显示后端原文，不伪造成功
    formError.value = brandErrorText(error)
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.form-alert {
  margin-bottom: 12px;
}

.form-hint {
  margin-left: 8px;
  font-size: 11.5px;
  color: var(--qc-ink-3);
}
</style>
