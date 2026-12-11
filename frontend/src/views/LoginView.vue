<template>
  <div class="login">
    <section class="login__brand">
      <div class="login__logo">Q</div>
      <h1 class="login__headline">把 5 个千川账户<br />收进一个操作台</h1>
      <p class="login__desc">
        直播间盯盘、经营分析、批量调控，<br />
        服务端鉴权与操作审计全程留痕。
      </p>
      <ul class="login__points">
        <li><span></span>小时级消耗 / 成交 / ROI 趋势</li>
        <li><span></span>无权限与无数据严格区分</li>
        <li><span></span>批量变更二次确认 + 可回滚</li>
      </ul>
      <p class="login__foot">ROI 口径：千川广告归因，不与抖店全店口径混算</p>
    </section>

    <section class="login__panel">
      <div class="login__box">
        <h2 class="login__title">员工登录</h2>
        <p class="login__sub">账号由管理员录入并分配职能</p>

        <el-form
          ref="formRef"
          :model="form"
          :rules="rules"
          label-position="top"
          size="large"
          @submit.prevent="submit"
        >
          <el-form-item label="用户名" prop="username">
            <el-input v-model="form.username" placeholder="请输入用户名" autocomplete="username">
              <template #prefix><el-icon><User /></el-icon></template>
            </el-input>
          </el-form-item>
          <el-form-item label="密码" prop="password">
            <el-input
              v-model="form.password"
              type="password"
              show-password
              placeholder="请输入密码"
              autocomplete="current-password"
              @keyup.enter="submit"
            >
              <template #prefix><el-icon><Lock /></el-icon></template>
            </el-input>
          </el-form-item>
          <el-button type="primary" class="login__submit" :loading="loading" @click="submit">
            登录工作台
          </el-button>
        </el-form>

        <div class="login__demo">
          <p class="login__demo-title">演示账号（密码同用户名规则）</p>
          <div class="login__demo-list">
            <button
              v-for="item in demoAccounts"
              :key="item.username"
              type="button"
              @click="fillDemo(item)"
            >
              {{ item.label }} · {{ item.username }}
            </button>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const formRef = ref(null)
const loading = ref(false)
const form = reactive({ username: '', password: '' })
const rules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
}

const demoAccounts = [
  { label: '管理员', username: 'admin', password: 'Admin@123' },
  { label: '投手', username: 'buyer01', password: 'Buyer@123' },
  { label: '运营', username: 'operator01', password: 'Operator@123' },
  { label: '剪辑', username: 'editor01', password: 'Editor@123' },
]

const fillDemo = (item) => {
  form.username = item.username
  form.password = item.password
}

const submit = async () => {
  await formRef.value.validate()
  loading.value = true
  try {
    await auth.login(form)
    ElMessage.success(`欢迎回来，${auth.user.name}`)
    router.replace(route.query.redirect || auth.landingPath)
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login {
  min-height: 100vh;
  display: grid;
  grid-template-columns: 1.05fr 1fr;
  background: var(--qc-bg);
}

.login__brand {
  background:
    radial-gradient(circle at 78% 18%, rgba(23, 65, 94, 0.55), transparent 45%),
    linear-gradient(150deg, #0d151b 0%, #101e28 58%, #17415e 100%);
  color: #dfe6ea;
  padding: 64px 56px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  position: relative;
  overflow: hidden;
}

.login__brand::after {
  content: '';
  position: absolute;
  inset: auto -120px -160px auto;
  width: 360px;
  height: 360px;
  border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, 0.12);
  box-shadow: 0 0 0 60px rgba(255, 255, 255, 0.03);
}

.login__logo {
  width: 38px;
  height: 38px;
  border-radius: var(--qc-radius-sm);
  background: #fff;
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 18px;
  color: var(--qc-ink);
  margin-bottom: 38px;
}

.login__headline {
  font-size: 34px;
  line-height: 1.3;
  letter-spacing: -0.03em;
  margin: 0 0 18px;
  color: #f7f9fa;
  font-weight: 700;
}

.login__desc {
  font-size: 13.5px;
  line-height: 1.9;
  color: #9fb0bb;
  margin: 0 0 30px;
}

.login__points {
  list-style: none;
  padding: 0;
  margin: 0 0 46px;
  display: grid;
  gap: 12px;
  font-size: 12.5px;
  color: #c3cfd6;
}

.login__points li {
  display: flex;
  align-items: center;
  gap: 10px;
}

.login__points span {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #7fb3a3;
  box-shadow: 0 0 0 4px rgba(127, 179, 163, 0.14);
}

.login__foot {
  font-size: 10.5px;
  color: #7d8b94;
  letter-spacing: 0.02em;
  margin: 0;
}

.login__panel {
  display: grid;
  place-items: center;
  padding: 48px 32px;
}

.login__box {
  width: 100%;
  max-width: 380px;
}

.login__title {
  font-size: 26px;
  margin: 0 0 6px;
  letter-spacing: -0.02em;
}

.login__sub {
  color: var(--qc-ink-3);
  font-size: 13px;
  margin: 0 0 28px;
}

.login__submit {
  width: 100%;
  height: 44px;
  font-size: 15px;
  margin-top: 6px;
}

.login__demo {
  margin-top: 30px;
  border-top: 1px dashed var(--qc-line);
  padding-top: 18px;
}

.login__demo-title {
  font-size: 12px;
  color: var(--qc-ink-3);
  margin: 0 0 10px;
}

.login__demo-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.login__demo-list button {
  border: 1px solid var(--qc-line);
  background: #fff;
  color: var(--qc-ink-2);
  border-radius: var(--qc-radius-sm);
  padding: 6px 12px;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.login__demo-list button:hover {
  border-color: var(--qc-primary);
  color: var(--qc-primary);
  background: var(--qc-primary-soft);
}

@media (max-width: 960px) {
  .login {
    grid-template-columns: 1fr;
  }

  .login__brand {
    display: none;
  }
}
</style>
