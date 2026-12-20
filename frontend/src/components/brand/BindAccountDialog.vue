<template>
  <el-dialog
    :model-value="modelValue"
    :title="title"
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
      <el-form-item label="账号类型">
        <el-radio-group v-model="form.accountType" size="small">
          <el-radio-button
            v-for="type in typeOptions"
            :key="type.value"
            :value="type.value"
          >
            {{ type.label }}
          </el-radio-button>
        </el-radio-group>
      </el-form-item>

      <el-form-item v-if="matrix && candidates.length" label="账号来源">
        <el-radio-group v-model="form.mode" size="small">
          <el-radio value="existing">从已有账号选择</el-radio>
          <el-radio value="create">新建账号</el-radio>
        </el-radio-group>
      </el-form-item>

      <template v-if="form.mode === 'existing'">
        <el-form-item label="选择账号" prop="accountId">
          <el-select v-model="form.accountId" filterable placeholder="选择未归组的账号" style="width: 100%">
            <el-option
              v-for="account in candidates"
              :key="account.id"
              :label="accountLabel(account)"
              :value="account.id"
            />
          </el-select>
        </el-form-item>
      </template>

      <template v-else>
        <el-form-item label="外部 ID" prop="externalId">
          <el-select
            v-if="form.accountType === 'qianchuan'"
            v-model="form.externalId"
            filterable
            allow-create
            default-first-option
            clearable
            placeholder="选择千川账户，或直接输入 advertiser_id"
            style="width: 100%"
          >
            <el-option
              v-for="advertiser in advertisers"
              :key="advertiser.id"
              :label="advertiserLabel(advertiser)"
              :value="advertiser.id"
              :disabled="isOtherBrand(advertiser)"
            />
          </el-select>
          <el-input
            v-else
            v-model="form.externalId"
            maxlength="64"
            :placeholder="externalPlaceholder"
          />
        </el-form-item>
        <el-form-item label="显示名称">
          <el-input v-model="form.displayName" maxlength="128" placeholder="品牌内自定义名，如「一号店」" />
        </el-form-item>
        <p class="dialog-hint">{{ typeHint }}</p>
      </template>
    </el-form>

    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="submit">
        {{ matrix ? '绑定' : '添加' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import {
  bindMatrixAccount,
  brandErrorText,
  createBrandAccount,
} from '@/api/modules/brand'
import { BRAND_ACCOUNT_TYPE } from '@/constants'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  brandId: { type: [Number, String], required: true },
  // 传矩阵号表示「把账号挂进该矩阵号」；null 表示新建品牌账号
  matrix: { type: Object, default: null },
  defaultType: { type: String, default: 'matrix' },
  // 未归组账号（详情接口 ungroupedAccounts）
  ungroupedAccounts: { type: Array, default: () => [] },
  // /brands/options：{ advertisers: [], doudianShops: [] }
  options: { type: Object, default: () => ({ advertisers: [], doudianShops: [] }) },
})
const emit = defineEmits(['update:modelValue', 'saved'])

const formRef = ref(null)
const submitting = ref(false)
const dialogError = ref('')
const form = reactive({
  accountType: 'matrix',
  mode: 'create',
  accountId: null,
  externalId: '',
  displayName: '',
})

const title = computed(() =>
  props.matrix
    ? `绑定账号到「${props.matrix.displayName || props.matrix.awemeId || '矩阵号'}」`
    : '添加账号',
)

const typeOptions = computed(() =>
  props.matrix
    ? [
        { value: 'doudian', label: BRAND_ACCOUNT_TYPE.doudian.label },
        { value: 'qianchuan', label: BRAND_ACCOUNT_TYPE.qianchuan.label },
      ]
    : [
        { value: 'matrix', label: BRAND_ACCOUNT_TYPE.matrix.label },
        { value: 'doudian', label: BRAND_ACCOUNT_TYPE.doudian.label },
        { value: 'qianchuan', label: BRAND_ACCOUNT_TYPE.qianchuan.label },
      ],
)

const candidates = computed(() =>
  props.ungroupedAccounts.filter((item) => item.accountType === form.accountType),
)

const advertisers = computed(() => props.options.advertisers || [])

const externalPlaceholder = computed(() => {
  if (form.accountType === 'matrix') return '抖音号 aweme_id，如 7xxxxxxxxxxxx'
  if (form.accountType === 'doudian') return '抖店店铺 ID（shop_id）'
  return '千川账户 advertiser_id'
})

const typeHint = computed(() => {
  if (form.accountType === 'matrix') {
    return '矩阵号 = 一个开播抖音号；主播挂在矩阵号下，抖店与千川账号也通过矩阵号归组。'
  }
  if (form.accountType === 'qianchuan') {
    return '千川账号必须已存在于账户列表；已归属其他品牌的账户会显示「已属」且不可选。'
  }
  return '抖店账号暂为人工建档（无店铺主数据接口），同一店铺 ID 全系统只能归属一个品牌。'
})

const rules = {
  externalId: [{ required: true, message: '请填写或选择外部 ID', trigger: 'blur' }],
}

const isOtherBrand = (advertiser) =>
  Boolean(advertiser.boundBrandId) && String(advertiser.boundBrandId) !== String(props.brandId)

const advertiserLabel = (advertiser) => {
  const suffix = isOtherBrand(advertiser)
    ? `已属：${advertiser.boundBrandName || `品牌 ${advertiser.boundBrandId}`}`
    : advertiser.authStatus === 'pending'
      ? '无接口权限'
      : '未归属'
  return `${advertiser.name || advertiser.id}（${advertiser.id}）· ${suffix}`
}

const accountLabel = (account) =>
  `${account.displayName || account.externalId}（${account.externalId}）`

const syncForm = () => {
  dialogError.value = ''
  form.accountType = props.matrix ? props.defaultType : 'matrix'
  form.mode = props.matrix && candidates.value.length ? 'existing' : 'create'
  form.accountId = null
  form.externalId = ''
  form.displayName = ''
  formRef.value?.clearValidate()
}

// 切类型后清空上一类型的值，避免抖店 ID 被当成千川 ID 提交
watch(
  () => form.accountType,
  () => {
    form.accountId = null
    form.externalId = ''
    form.displayName = ''
    form.mode = props.matrix && candidates.value.length ? 'existing' : 'create'
  },
)

const submit = async () => {
  dialogError.value = ''
  if (form.mode === 'existing') {
    if (!form.accountId) {
      dialogError.value = '请选择要绑定的账号'
      return
    }
  } else {
    const valid = await formRef.value?.validate().catch(() => false)
    if (!valid) return
  }
  submitting.value = true
  try {
    if (form.mode === 'existing') {
      await bindMatrixAccount(props.brandId, props.matrix.id, { accountId: form.accountId })
      ElMessage.success('账号已绑定到矩阵号')
    } else {
      const payload = {
        accountType: form.accountType,
        externalId: form.externalId.trim(),
        displayName: form.displayName.trim(),
      }
      const created = await createBrandAccount(props.brandId, payload)
      if (props.matrix) {
        const accountId = created?.id ?? created?.accountId
        if (accountId === undefined || accountId === null) {
          ElMessage.warning('账号已创建，但接口未返回账号 ID；请到「未归组账号」区手动挂到矩阵号')
        } else {
          await bindMatrixAccount(props.brandId, props.matrix.id, { accountId })
          ElMessage.success('账号已创建并绑定到矩阵号')
        }
      } else {
        ElMessage.success('账号已添加')
      }
    }
    emit('update:modelValue', false)
    emit('saved')
  } catch (error) {
    // 409（已属其他品牌 / 千川已绑矩阵号）显示后端原因，不伪造成功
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
</style>
