<template>
  <el-dialog
    :model-value="modelValue"
    :title="isEdit ? '编辑员工' : '新建员工'"
    width="560"
    @update:model-value="emit('update:modelValue', $event)"
    @open="syncForm"
  >
    <el-form ref="formRef" :model="form" :rules="rules" label-width="92px">
      <el-form-item label="用户名" prop="username">
        <el-input
          v-model="form.username"
          :disabled="isEdit"
          placeholder="登录用，2-64 位"
          maxlength="64"
        />
      </el-form-item>
      <el-form-item label="姓名" prop="name">
        <el-input v-model="form.name" placeholder="真实姓名" maxlength="64" />
      </el-form-item>
      <el-form-item v-if="!isEdit" label="初始密码" prop="password">
        <el-input v-model="form.password" type="password" show-password placeholder="至少 6 位" />
      </el-form-item>
      <el-form-item label="职能角色" prop="roleCode">
        <el-select v-model="form.roleCode" style="width: 100%">
          <el-option
            v-for="role in roles"
            :key="role.code"
            :label="`${role.name}（${role.code}）`"
            :value="role.code"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="数据范围">
        <el-radio-group v-model="form.dataScope">
          <el-radio value="all">全部账户</el-radio>
          <el-radio value="bound">仅绑定账户</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.dataScope === 'bound'" label="绑定账户">
        <el-select
          v-model="form.advertiserIds"
          multiple
          filterable
          collapse-tags
          collapse-tags-tooltip
          placeholder="选择可见的千川账户"
          style="width: 100%"
        >
          <el-option
            v-for="account in accounts"
            :key="account.advertiserId"
            :label="`${account.name}（${account.advertiserId}）`"
            :value="account.advertiserId"
            :disabled="account.authStatus === 'pending'"
          />
        </el-select>
        <p class="hint">运营角色走《只看绑定直播间/账户》行级过滤，本期先绑定账户。</p>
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

import { createUser, updateUser } from '@/api/modules/admin'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  user: { type: Object, default: null },
  roles: { type: Array, default: () => [] },
  accounts: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue', 'saved'])

const formRef = ref(null)
const submitting = ref(false)
const form = reactive({
  username: '',
  name: '',
  password: '',
  roleCode: 'buyer',
  dataScope: 'all',
  advertiserIds: [],
})

const isEdit = computed(() => Boolean(props.user && props.user.id))

const rules = {
  username: [{ required: true, min: 2, max: 64, message: '请输入 2-64 位用户名', trigger: 'blur' }],
  name: [{ required: true, message: '请输入姓名', trigger: 'blur' }],
  password: [{ required: true, min: 6, message: '初始密码至少 6 位', trigger: 'blur' }],
  roleCode: [{ required: true, message: '请选择角色', trigger: 'change' }],
}

const syncForm = () => {
  if (isEdit.value) {
    const { username, name, roleCode, dataScope, advertiserIds } = props.user
    Object.assign(form, {
      username,
      name,
      password: '',
      roleCode,
      dataScope: dataScope || 'all',
      advertiserIds: advertiserIds || [],
    })
  } else {
    Object.assign(form, {
      username: '',
      name: '',
      password: '',
      roleCode: 'buyer',
      dataScope: 'all',
      advertiserIds: [],
    })
  }
  formRef.value?.clearValidate()
}

const submit = async () => {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return
  submitting.value = true
  try {
    const payload = {
      name: form.name,
      roleCode: form.roleCode,
      dataScope: form.dataScope,
      advertiserIds: form.dataScope === 'bound' ? form.advertiserIds : [],
    }
    if (isEdit.value) {
      await updateUser(props.user.id, payload)
    } else {
      await createUser({ ...payload, username: form.username, password: form.password })
    }
    ElMessage.success('已保存')
    emit('update:modelValue', false)
    emit('saved')
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.hint {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--qc-ink-3);
}
</style>
